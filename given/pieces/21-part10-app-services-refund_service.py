import uuid

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm.exc import StaleDataError

from app.core.errors import KeyReusedError, RefundNotAllowedError
from app.db.models import Payment, PaymentStatus, Refund, RefundStatus
from app.gateways.base import GatewayError
from app.gateways.registry import GatewayRegistry
from app.repositories.payment_repository import PaymentRepository
from app.repositories.refund_repository import RefundRepository
from app.schemas.payment import RefundRequest
from app.services.payment_service import PaymentService


class RefundService:
    def __init__(self, payments: PaymentService, payment_repo: PaymentRepository, refunds: RefundRepository,
                 gateways: GatewayRegistry):
        self.payments = payments
        self.payment_repo = payment_repo
        self.refunds = refunds
        self.gateways = gateways

    async def list(self, user_id: str, payment_id: uuid.UUID) -> list[Refund]:
        await self.payments.get(user_id, payment_id)  # somebody else's payment is a 404
        return await self.refunds.for_payment(payment_id)

    async def refund(self, user_id: str, payment_id: uuid.UUID, key: str, request: RefundRequest) -> tuple[Refund, bool]:
        # The same pattern as a payment: the key, a row first, then the gateway, then the answer. No transaction stays open.
        payment = await self.payments.get(user_id, payment_id)
        earlier = await self.refunds.by_payment_and_key(payment_id, key)
        if earlier is not None:
            return self.repeat(earlier, request), False
        self.check(payment, request.amount)
        try:
            refund = await self.refunds.save(Refund(payment_id=payment_id, idempotency_key=key, amount=request.amount,
                                                    status=RefundStatus.PENDING))
        except IntegrityError:
            return self.repeat(await self.refunds.by_payment_and_key(payment_id, key), request), False
        try:
            answer = await self.gateways.get(payment.gateway).refund(payment, request.amount, str(refund.id))
        except GatewayError as error:
            # A clear no is a FAILED refund. No answer means we do not know: the refund stays PENDING, and a person
            # looks at it. The gateway got our key, so asking again with the same key is safe.
            refund.failure_reason = str(error)[:500]
            if not error.outcome_unknown:
                refund.status = RefundStatus.FAILED
            await self.refunds.save(refund)
            raise
        refund.gateway_refund_id = answer.id
        refund.status = answer.status
        refund = await self.refunds.save(refund)
        if refund.status != RefundStatus.FAILED:
            await self.book(payment_id, request.amount)
        return refund, True

    def repeat(self, earlier: Refund, request: RefundRequest) -> Refund:
        # The same key is only the same refund if the amount is the same too.
        if earlier.amount != request.amount:
            raise KeyReusedError("This Idempotency-Key was already used for a different refund")
        return earlier

    def check(self, payment: Payment, amount: int) -> None:
        if payment.status not in (PaymentStatus.PAID, PaymentStatus.PARTIALLY_REFUNDED):
            raise RefundNotAllowedError(f"Only a paid payment can be refunded. This one is {payment.status}")
        left = payment.amount - payment.refunded_amount
        if amount > left:
            raise RefundNotAllowedError(f"Only {left} is left to refund")

    async def book(self, payment_id: uuid.UUID, amount: int) -> None:
        # Adds the refund to the payment. If another update came first, read the payment again and add it again.
        # The money has already gone back, so this must not be lost.
        for attempt in range(1, 4):
            payment = await self.payment_repo.by_id(payment_id)
            payment.refunded_amount += amount
            if payment.refunded_amount == payment.amount:
                payment.status = PaymentStatus.REFUNDED
            elif payment.status == PaymentStatus.PAID:
                payment.status = PaymentStatus.PARTIALLY_REFUNDED
            try:
                await self.payment_repo.save(payment)
                return
            except StaleDataError:
                if attempt == 3:
                    raise
