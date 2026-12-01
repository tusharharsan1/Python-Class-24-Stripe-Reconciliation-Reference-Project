import time

import httpx

from app.core.config import Settings
from app.db.models import Payment
from app.gateways.base import GatewayError, GatewayLink, GatewayState, GatewayStatus


class RazorpayGateway:
    """All the talk with Razorpay lives in this one class. A payment link: POST /v1/payment_links, JSON, basic auth."""
    def __init__(self, settings: Settings):
        self.http = httpx.AsyncClient(base_url=settings.razorpay_base_url,
                                      auth=(settings.razorpay_key_id, settings.razorpay_key_secret),
                                      timeout=httpx.Timeout(5.0, connect=2.0))
        self.has_keys = bool(settings.razorpay_key_id and settings.razorpay_key_secret)
        self.expiry_minutes = settings.payment_link_expiry_minutes
        self.callback_url = settings.payment_callback_url

    def body(self, payment: Payment) -> dict:
        # The same fields as our curl. The reference is our payment id: Razorpay refuses a second link with it.
        return {
            "amount": payment.amount,
            "currency": payment.currency,
            "description": payment.description,
            "reference_id": str(payment.id),
            "expire_by": int(time.time()) + self.expiry_minutes * 60,
            "callback_url": self.callback_url,
            "callback_method": "get",
        }

    async def call(self, method: str, path: str, **kwargs) -> dict:
        """Every call to Razorpay goes through here: the keys are checked, and every failure becomes one GatewayError."""
        if not self.has_keys:
            raise GatewayError("RAZORPAY_KEY_ID and RAZORPAY_KEY_SECRET are not set")
        try:
            response = await self.http.request(method, path, **kwargs)
        except httpx.HTTPError as error:
            raise GatewayError(f"Razorpay did not answer: {type(error).__name__}", outcome_unknown=True)
        if response.is_error:
            raise GatewayError(f"Razorpay answered {response.status_code}: {response.text}")
        return response.json()

    async def create_link(self, payment: Payment) -> GatewayLink:
        data = await self.call("POST", "/v1/payment_links", json=self.body(payment))
        return GatewayLink(data["id"], data["short_url"])

    async def fetch_state(self, payment: Payment) -> GatewayState:
        # We ask: what happened to this link? Razorpay answers with the truth, not with a guess.
        data = await self.call("GET", f"/v1/payment_links/{payment.gateway_reference}")
        captured = [p["payment_id"] for p in data.get("payments") or [] if p.get("status") == "captured"]
        return GatewayState(self.status_of(data["status"]), data.get("amount_paid", 0), data.get("currency"),
                            captured[0] if captured else None)

    @staticmethod
    def status_of(status: str) -> GatewayStatus:
        # Razorpay's words become our words. A link that is created, or partly paid, is still OPEN: nothing to change yet.
        match status:
            case "paid":
                return GatewayStatus.PAID
            case "expired":
                return GatewayStatus.EXPIRED
            case "cancelled":
                return GatewayStatus.CANCELLED
            case _:
                return GatewayStatus.OPEN

    async def close(self) -> None:
        await self.http.aclose()
