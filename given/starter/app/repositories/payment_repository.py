import uuid
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.exc import StaleDataError

from app.db.models import Payment, PaymentStatus


class PaymentRepository:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def by_user_and_key(self, user_id: str, key: str) -> Payment | None:
        return await self.session.scalar(
            select(Payment).where(Payment.user_id == user_id, Payment.idempotency_key == key))

    async def by_id_and_user(self, payment_id: uuid.UUID, user_id: str) -> Payment | None:
        # Somebody else's payment is "not found", not "forbidden".
        return await self.session.scalar(select(Payment).where(Payment.id == payment_id, Payment.user_id == user_id))

    async def by_id(self, payment_id: uuid.UUID) -> Payment | None:
        return await self.session.get(Payment, payment_id, populate_existing=True)  # always read it fresh

    async def by_gateway_and_reference(self, gateway: str, reference: str) -> Payment | None:
        return await self.session.scalar(
            select(Payment).where(Payment.gateway == gateway, Payment.gateway_reference == reference))

    async def waiting_ids(self, created_before: datetime) -> list[uuid.UUID]:
        # The payments that are still PENDING and older than the given time: the job asks about these.
        rows = await self.session.scalars(select(Payment.id).where(Payment.status == PaymentStatus.PENDING,
                                                                   Payment.created_at < created_before))
        return list(rows)

    async def save(self, payment: Payment) -> Payment:
        self.session.add(payment)
        try:
            await self.session.commit()  # each save is its own short transaction
        except (IntegrityError, StaleDataError):
            await self.session.rollback()
            raise
        return payment
