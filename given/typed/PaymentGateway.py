class PaymentGateway(ABC):
    # What every gateway must do for ShopNest, in our words. A new gateway is a new class that inherits from this.
    name: str  # RAZORPAY or STRIPE: saved in the payment row, and used in the address of the webhook

    @abstractmethod
    async def create_link(self, payment: Payment) -> GatewayLink: ...

    @abstractmethod
    async def fetch_state(self, payment: Payment) -> GatewayState: ...
