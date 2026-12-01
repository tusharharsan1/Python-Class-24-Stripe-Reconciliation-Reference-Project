from datetime import UTC, timedelta

import httpx

from app.core.config import Settings
from app.db.models import Payment, utc_now
from app.gateways.base import GatewayError, GatewayLink, GatewayState, GatewayStatus, PaymentGateway


class StripeGateway(PaymentGateway):
    """A Stripe Checkout Session: POST /v1/checkout/sessions. The login is the secret key (and an empty password).
    The body is NOT JSON: it is a form, like  line_items[0][quantity]=1"""
    name = "STRIPE"

    def __init__(self, settings: Settings):
        self.http = httpx.AsyncClient(base_url=settings.stripe_base_url, auth=(settings.stripe_secret_key, ""),
                                      timeout=httpx.Timeout(5.0, connect=2.0))
        self.has_key = bool(settings.stripe_secret_key)
        self.expiry_minutes = settings.stripe_session_expiry_minutes
        self.callback_url = settings.payment_callback_url

    def form(self, payment: Payment) -> dict:
        # The time comes from the payment, not from the clock: a repeated call must have exactly the same fields,
        # or Stripe refuses the key (idempotency_error).
        expires_at = (payment.created_at or utc_now()) + timedelta(minutes=self.expiry_minutes)
        return {
            "mode": "payment",
            "success_url": self.callback_url + "?session_id={CHECKOUT_SESSION_ID}",
            "client_reference_id": str(payment.id),
            "expires_at": int(expires_at.replace(tzinfo=UTC).timestamp()),
            "line_items[0][quantity]": 1,
            "line_items[0][price_data][currency]": payment.currency.lower(),
            "line_items[0][price_data][unit_amount]": payment.amount,  # the smallest unit: cents for usd
            "line_items[0][price_data][product_data][name]": payment.description,
        }

    async def call(self, method: str, path: str, **kwargs) -> dict:
        """Every call to Stripe goes through here, like for Razorpay: the same check, and the same one GatewayError."""
        if not self.has_key:
            raise GatewayError("STRIPE_SECRET_KEY is not set")
        try:
            response = await self.http.request(method, path, **kwargs)
        except httpx.HTTPError as error:
            raise GatewayError(f"Stripe did not answer: {type(error).__name__}", outcome_unknown=True)
        if response.is_error:
            raise GatewayError(f"Stripe answered {response.status_code}: {response.text}")
        return response.json()

    async def create_link(self, payment: Payment) -> GatewayLink:
        # The Idempotency-Key is our payment id. If we send this call twice, Stripe makes one session and answers the same.
        session = await self.call("POST", "/v1/checkout/sessions", data=self.form(payment),
                                  headers={"Idempotency-Key": str(payment.id)})
        return GatewayLink(session["id"], session["url"])

    async def fetch_state(self, payment: Payment) -> GatewayState:
        session = await self.call("GET", f"/v1/checkout/sessions/{payment.gateway_reference}")
        status = self.status_of(session)
        paid = (session.get("amount_total") or 0) if status == GatewayStatus.PAID else 0
        currency = session.get("currency")
        return GatewayState(status, paid, currency.upper() if currency else None, session.get("payment_intent"))

    @staticmethod
    def status_of(session: dict) -> GatewayStatus:
        match session["status"]:
            case "complete":
                return GatewayStatus.PAID if session.get("payment_status") == "paid" else GatewayStatus.OPEN
            case "expired":
                return GatewayStatus.EXPIRED
            case _:
                return GatewayStatus.OPEN

    async def close(self) -> None:
        await self.http.aclose()
