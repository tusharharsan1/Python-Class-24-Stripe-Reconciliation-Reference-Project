import uuid
from datetime import UTC, datetime
from enum import StrEnum

from sqlalchemy import BigInteger, DateTime, ForeignKey, String, Text, UniqueConstraint, Uuid
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, validates

from app.core.errors import IllegalMoveError
from app.core.ids import new_id


def utc_now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


class PaymentStatus(StrEnum):
    CREATED = "CREATED"
    PENDING = "PENDING"
    PAID = "PAID"
    PARTIALLY_REFUNDED = "PARTIALLY_REFUNDED"
    REFUNDED = "REFUNDED"
    EXPIRED = "EXPIRED"
    CANCELLED = "CANCELLED"
    FAILED = "FAILED"

    def can_move_to(self, next_status: "PaymentStatus") -> bool:
        return next_status in ALLOWED_MOVES.get(self, set())


ALLOWED_MOVES = {
    PaymentStatus.CREATED: {PaymentStatus.PENDING, PaymentStatus.FAILED},
    PaymentStatus.PENDING: {PaymentStatus.PAID, PaymentStatus.EXPIRED, PaymentStatus.CANCELLED},
    PaymentStatus.PAID: {PaymentStatus.PARTIALLY_REFUNDED, PaymentStatus.REFUNDED},
    PaymentStatus.PARTIALLY_REFUNDED: {PaymentStatus.REFUNDED},
}  # REFUNDED, EXPIRED, CANCELLED and FAILED are final: no arrow leaves them


class Base(DeclarativeBase):
    pass


class Payment(Base):
    __tablename__ = "payment"
    __table_args__ = (UniqueConstraint("user_id", "idempotency_key", name="uk_payment_user_key"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=new_id)
    user_id: Mapped[str] = mapped_column(String(64))
    idempotency_key: Mapped[str] = mapped_column(String(100))
    order_ref: Mapped[str] = mapped_column(String(64), index=True)
    amount: Mapped[int] = mapped_column(BigInteger)  # the smallest unit of the currency: paise for INR, cents for USD
    currency: Mapped[str] = mapped_column(String(3))
    description: Mapped[str | None] = mapped_column(String(255))
    status: Mapped[str] = mapped_column(String(20))
    gateway: Mapped[str] = mapped_column(String(20), default="RAZORPAY")  # who has this payment: RAZORPAY or STRIPE
    gateway_reference: Mapped[str | None] = mapped_column(String(100), index=True)  # plink_... or cs_test_...
    gateway_payment_id: Mapped[str | None] = mapped_column(String(100))  # pay_... or pi_...: needed to give money back
    payment_url: Mapped[str | None] = mapped_column(String(2000))  # a real Stripe address is about 400 letters
    failure_reason: Mapped[str | None] = mapped_column(String(500))
    refunded_amount: Mapped[int] = mapped_column(BigInteger, default=0)  # given back, or on its way back
    version: Mapped[int] = mapped_column(BigInteger)  # goes up by one on every update: stops two writers
    # The times are made in Python, so the row knows them after a save without asking the database again.
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, onupdate=utc_now)

    # An UPDATE says "... WHERE id = ? AND version = ?". If somebody else saved first, no row matches,
    # and SQLAlchemy raises StaleDataError instead of overwriting their change.
    __mapper_args__ = {"version_id_col": version}

    @validates("status")
    def check_move(self, key: str, next_status: str) -> str:
        if self.status is not None and not PaymentStatus(self.status).can_move_to(PaymentStatus(next_status)):
            raise IllegalMoveError(f"A payment cannot move from {self.status} to {next_status}")
        return next_status


class RefundStatus(StrEnum):
    PENDING = "PENDING"  # the gateway has the request (or we do not know yet), the money is on its way
    PROCESSED = "PROCESSED"  # the money went back
    FAILED = "FAILED"  # it did not


class Refund(Base):
    __tablename__ = "refund"
    __table_args__ = (UniqueConstraint("payment_id", "idempotency_key", name="uk_refund_payment_key"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=new_id)
    payment_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("payment.id"))
    idempotency_key: Mapped[str] = mapped_column(String(100))
    amount: Mapped[int] = mapped_column(BigInteger)
    status: Mapped[str] = mapped_column(String(20), default=RefundStatus.PENDING)
    gateway_refund_id: Mapped[str | None] = mapped_column(String(100))  # rfnd_... or re_...
    failure_reason: Mapped[str | None] = mapped_column(String(500))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, onupdate=utc_now)


class WebhookEvent(Base):
    """One row for every webhook event we handled. The gateway and the event id are the key: one event is stored once."""
    __tablename__ = "webhook_event"

    gateway: Mapped[str] = mapped_column(String(20), primary_key=True)
    event_id: Mapped[str] = mapped_column(String(100), primary_key=True)
    event_name: Mapped[str] = mapped_column(String(60))
    payload: Mapped[str] = mapped_column(Text)  # the raw body: to look at later, or to play again after a bug fix
    received_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)
