from sqlalchemy import select
from sqlalchemy.dialects.mysql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import WebhookEvent
from app.gateways.base import GatewayEvent


class WebhookEventRepository:
    """The webhook events that we handled. We write an event AFTER the work: if we crash in between, the gateway sends
    the event again and we do the work again, which is safe, because asking the gateway (sync) can be repeated."""

    def __init__(self, session: AsyncSession):
        self.session = session

    async def seen(self, gateway: str, event_id: str) -> bool:
        found = await self.session.scalar(select(WebhookEvent.event_id).where(WebhookEvent.gateway == gateway,
                                                                              WebhookEvent.event_id == event_id))
        return found is not None

    async def remember(self, gateway: str, event: GatewayEvent, raw_body: bytes) -> None:
        # INSERT IGNORE: two copies of the same event at the same moment are stored once.
        await self.session.execute(insert(WebhookEvent).prefix_with("IGNORE").values(
            gateway=gateway, event_id=event.event_id, event_name=event.type[:60],
            payload=raw_body.decode("utf-8", errors="replace")))
        await self.session.commit()
