from app.core.errors import UnknownGatewayError
from app.gateways.base import PaymentGateway


class GatewayRegistry:
    """Keeps every gateway by its name, and hands out the right one."""

    def __init__(self, gateways: list[PaymentGateway]):
        self.by_name = {gateway.name: gateway for gateway in gateways}

    def get(self, name: str | None) -> PaymentGateway:
        gateway = self.by_name.get(name.upper()) if name else None
        if gateway is None:
            raise UnknownGatewayError(f"Unknown gateway: {name}. Use one of {sorted(self.by_name)}")
        return gateway

    async def close(self) -> None:
        for gateway in self.by_name.values():
            await gateway.close()  # each adapter closes its own web client
