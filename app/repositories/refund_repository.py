import uuid

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Refund


class RefundRepository:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def by_payment_and_key(self, payment_id: uuid.UUID, key: str) -> Refund | None:
        return await self.session.scalar(
            select(Refund).where(Refund.payment_id == payment_id, Refund.idempotency_key == key))

    async def for_payment(self, payment_id: uuid.UUID) -> list[Refund]:
        return list(await self.session.scalars(
            select(Refund).where(Refund.payment_id == payment_id).order_by(Refund.created_at)))

    async def save(self, refund: Refund) -> Refund:
        self.session.add(refund)
        try:
            await self.session.commit()
        except IntegrityError:
            await self.session.rollback()
            raise
        return refund
