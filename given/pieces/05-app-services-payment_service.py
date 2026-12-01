import logging
import uuid

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm.exc import StaleDataError

from app.core.errors import KeyReusedError, PaymentNotFoundError
from app.db.models import Payment, PaymentStatus
from app.gateways.base import GatewayError, GatewayState, GatewayStatus, PaymentGateway
from app.gateways.registry import GatewayRegistry
from app.repositories.payment_repository import PaymentRepository
from app.schemas.payment import CreatePaymentRequest

log = logging.getLogger("uvicorn.error")


class PaymentService:
    def __init__(self, repo: PaymentRepository, gateways: GatewayRegistry):
        self.repo = repo
        self.gateways = gateways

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
