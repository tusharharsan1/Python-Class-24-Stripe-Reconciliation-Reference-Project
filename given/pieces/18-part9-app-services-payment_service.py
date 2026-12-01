import logging
import uuid
from enum import StrEnum

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm.exc import StaleDataError

from app.core.errors import KeyReusedError, PaymentNotFoundError
from app.db.models import Payment, PaymentStatus
from app.gateways.base import GatewayError, GatewayEvent, GatewayState, GatewayStatus, PaymentGateway
from app.gateways.registry import GatewayRegistry
from app.repositories.payment_repository import PaymentRepository
from app.repositories.webhook_event_repository import WebhookEventRepository
from app.schemas.payment import CreatePaymentRequest

log = logging.getLogger("uvicorn.error")


class EventOutcome(StrEnum):
    """What a webhook call did. The value is the text that the door answers."""
    DONE = "Done"  # our payment moved
    SEEN_BEFORE = "Seen before"  # the same event id came again
    IGNORED = "Ignored"  # no news for us


class PaymentService:
    def __init__(self, repo: PaymentRepository, gateways: GatewayRegistry, events: WebhookEventRepository):
        self.repo = repo
        self.gateways = gateways
        self.events = events

    async def get(self, user_id: str, payment_id: uuid.UUID) -> Payment:
        payment = await self.repo.by_id_and_user(payment_id, user_id)
        if payment is None:
            raise PaymentNotFoundError("No such payment")
        return payment

    def new_payment(self, user_id: str, key: str, request: CreatePaymentRequest, gateway: PaymentGateway) -> Payment:
        # Copies the request into a new row. The status starts as CREATED.
        return Payment(user_id=user_id, idempotency_key=key, order_ref=request.order_ref, amount=request.amount,
                       currency=request.currency_code, gateway=gateway.name,
                       description=request.description or f"Payment for order {request.order_ref}",
                       status=PaymentStatus.CREATED)

    async def create(self, user_id: str, key: str, request: CreatePaymentRequest) -> tuple[Payment, bool]:
        # Gives back the payment and True for a new payment, or False when the same key came again.
        gateway = self.gateways.get(request.gateway_name)  # an unknown gateway is a 400, before anything is saved
        earlier = await self.repo.by_user_and_key(user_id, key)
        if earlier is not None:
            return self.repeat(earlier, request), False
        try:
            payment = await self.repo.save(self.new_payment(user_id, key, request, gateway))
        except IntegrityError as error:
            # Two requests with the same key came at the same moment. The unique key let only one in.
            log.info("Same key at the same moment: %s", error.orig)
            return self.repeat(await self.repo.by_user_and_key(user_id, key), request), False
        try:
            link = await gateway.create_link(payment)
        except GatewayError as error:
            payment.failure_reason = str(error)[:500]
            payment.status = PaymentStatus.FAILED
            await self.repo.save(payment)
            raise
        payment.gateway_reference = link.id
        payment.payment_url = link.url
        payment.status = PaymentStatus.PENDING
        return await self.repo.save(payment), True

    def repeat(self, earlier: Payment, request: CreatePaymentRequest) -> Payment:
        # The same key is only the same payment if the order, the amount, the currency and the gateway are the same too.
        if (earlier.amount != request.amount or earlier.order_ref != request.order_ref
                or earlier.currency != request.currency_code or earlier.gateway != request.gateway_name):
            raise KeyReusedError("This Idempotency-Key was already used for a different payment")
        return earlier

    async def sync(self, payment: Payment) -> Payment:
        # Ask the gateway what happened, and move our payment to match. Three doors call this: the sync door,
        # the webhook and the job. Whoever comes first, the answer is the same, because the gateway is the truth.
        if payment.status != PaymentStatus.PENDING:
            return payment  # only a PENDING payment waits for news
        payment_id = payment.id
        state = await self.gateways.get(payment.gateway).fetch_state(payment)
        if not self.apply(payment, state):
            return payment
        try:
            return await self.repo.save(payment)
        except StaleDataError:
            # Somebody else (the webhook, the job or another sync) changed this payment while we asked. Their answer wins.
            log.info("Payment %s was changed by somebody else first. We read it again.", payment_id)
            return await self.repo.by_id(payment_id)

    def apply(self, payment: Payment, state: GatewayState) -> bool:
        # Turns the gateway's state into our status. True when our payment changed.
        match state.status:
            case GatewayStatus.PAID:
                if state.amount_paid != payment.amount or (state.currency or "").upper() != payment.currency.upper():
                    log.warning("Payment %s: the gateway says %s %s paid, we expected %s %s. Not marked as paid.",
                                payment.id, state.amount_paid, state.currency, payment.amount, payment.currency)
                    return False
                payment.status = PaymentStatus.PAID
                payment.gateway_payment_id = state.payment_id
            case GatewayStatus.EXPIRED:
                payment.status = PaymentStatus.EXPIRED
            case GatewayStatus.CANCELLED:
                payment.status = PaymentStatus.CANCELLED
            case GatewayStatus.OPEN:
                return False  # nothing to change yet
        log.info("Payment %s moved to %s", payment.id, payment.status)
        return True

    async def handle_event(self, gateway: str, event: GatewayEvent, raw_body: bytes) -> EventOutcome:
        if await self.events.seen(gateway, event.event_id):
            return EventOutcome.SEEN_BEFORE
        payment = await self.repo.by_gateway_and_reference(gateway, event.reference)
        outcome = await self.sync_after(event, payment) if payment else self.unknown(gateway, event)
        await self.events.remember(gateway, event, raw_body)
        return outcome

    async def sync_after(self, event: GatewayEvent, payment: Payment) -> EventOutcome:
        # Asks the gateway about the payment of an event. DONE when our payment moved, IGNORED when there was no news.
        before = payment.status
        if before in (PaymentStatus.EXPIRED, PaymentStatus.CANCELLED):
            log.warning("Webhook event %s is about payment %s, which is already %s. If the customer paid late, "
                        "this needs a refund.", event.event_id, payment.id, before)
        after = await self.sync(payment)
        return EventOutcome.DONE if after.status != before else EventOutcome.IGNORED

    def unknown(self, gateway: str, event: GatewayEvent) -> EventOutcome:
        log.warning("Webhook event %s is about %s %s, which we do not know.", event.event_id, gateway, event.reference)
        return EventOutcome.IGNORED
