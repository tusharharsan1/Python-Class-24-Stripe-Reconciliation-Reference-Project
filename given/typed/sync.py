    async def sync(self, payment: Payment) -> Payment:
        if payment.status != PaymentStatus.PENDING:
            return payment  # only a PENDING payment waits for news
        state = await self.gateway.fetch_state(payment)
        return await self.repo.save(payment) if self.apply(payment, state) else payment
