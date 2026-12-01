import asyncio
import logging
from collections.abc import Callable
from datetime import timedelta

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.models import utc_now
from app.repositories.payment_repository import PaymentRepository
from app.services.payment_service import PaymentService

log = logging.getLogger("uvicorn.error")


class ReconciliationJob:
    """Every few minutes: ask the gateway about the payments that wait too long. A lost webhook is found here.
    It knows no gateway: it calls sync, and sync knows which gateway to ask."""

    def __init__(self, sessions: async_sessionmaker, service_for: Callable[[AsyncSession], PaymentService],
                 min_age_minutes: int):
        self.sessions = sessions
        self.service_for = service_for  # makes the payment service for one session (main.py says how)
        self.min_age_minutes = min_age_minutes

    async def run(self) -> int:
        async with self.sessions() as session:
            waiting = await PaymentRepository(session).waiting_ids(
                utc_now() - timedelta(minutes=self.min_age_minutes))
        for payment_id in waiting:
            try:
                async with self.sessions() as session:  # each payment has its own session and its own try
                    service = self.service_for(session)
                    await service.sync(await service.repo.by_id(payment_id))
            except Exception as error:  # one bad payment must not stop the others
                log.warning("Could not check payment %s: %s", payment_id, error)
        if waiting:
            log.info("Reconciliation: asked the gateway about %d waiting payments", len(waiting))
        return len(waiting)

    async def every(self, seconds: int) -> None:
        """Runs the job, waits, and runs it again, until the service stops."""
        while True:
            try:
                await self.run()
            except Exception as error:  # the database is down, for example: try again next time
                log.warning("Reconciliation failed: %s", error)
            await asyncio.sleep(seconds)
