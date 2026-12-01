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
