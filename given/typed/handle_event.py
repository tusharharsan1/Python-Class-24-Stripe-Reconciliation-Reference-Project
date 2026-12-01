    async def handle_event(self, gateway: str, event: GatewayEvent, raw_body: bytes) -> EventOutcome:
        if await self.events.seen(gateway, event.event_id):
            return EventOutcome.SEEN_BEFORE
        payment = await self.repo.by_gateway_and_reference(gateway, event.reference)
        outcome = await self.sync_after(event, payment) if payment else self.unknown(gateway, event)
        await self.events.remember(gateway, event, raw_body)
        return outcome
