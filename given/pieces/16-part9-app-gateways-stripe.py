import json
import time
from collections.abc import Mapping
from datetime import UTC, timedelta

import httpx

from app.core.config import Settings
from app.core.errors import InvalidWebhookError
from app.db.models import Payment, RefundStatus, utc_now
from app.gateways.base import (GatewayError, GatewayEvent, GatewayLink, GatewayRefund, GatewayState, GatewayStatus,
                               PaymentGateway)
from app.gateways.signatures import stripe_matches

# The events that tell us a session changed. Stripe sends many more types: we answer 200 and ignore them.
OUR_EVENTS = {"checkout.session.completed", "checkout.session.expired",
              "checkout.session.async_payment_succeeded", "checkout.session.async_payment_failed"}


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
        self.webhook_secret = settings.stripe_webhook_secret
        self.tolerance = settings.stripe_webhook_tolerance_seconds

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

    def parse_event(self, raw_body: bytes, headers: Mapping[str, str]) -> GatewayEvent | None:
        # The signature is checked first, on the raw bytes. Then we read only the event and the id of the session.
        if not stripe_matches(self.webhook_secret, raw_body, headers.get("stripe-signature"), int(time.time()),
                              self.tolerance):
            raise InvalidWebhookError("Bad signature")
        try:
            event = json.loads(raw_body)
            event_type, session_id = event["type"], event["data"]["object"]["id"]
        except (ValueError, KeyError, TypeError):
            return None  # signed by Stripe, but not a body that we understand: not for us
        if event_type not in OUR_EVENTS:
            return None
        return GatewayEvent(event["id"], event_type, session_id)

    async def refund(self, payment: Payment, amount: int, refund_key: str) -> GatewayRefund:
        # Stripe wants the payment intent (pi_...). The Idempotency-Key is our own id of the refund: never two refunds.
        data = await self.call("POST", "/v1/refunds", data={"payment_intent": payment.gateway_payment_id,
                                                           "amount": amount},
                               headers={"Idempotency-Key": refund_key})
        status = {"succeeded": RefundStatus.PROCESSED, "failed": RefundStatus.FAILED,
                  "canceled": RefundStatus.FAILED}.get(data["status"], RefundStatus.PENDING)
        return GatewayRefund(data["id"], status)

    async def close(self) -> None:
        await self.http.aclose()
