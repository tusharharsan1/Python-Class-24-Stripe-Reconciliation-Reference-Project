import json
import time
import uuid
from datetime import UTC, datetime
from urllib.parse import parse_qs

import httpx
import pytest
import respx

from app.core.config import Settings
from app.core.errors import InvalidWebhookError
from app.db.models import Payment, RefundStatus
from app.gateways.base import GatewayError, GatewayStatus
from app.gateways.stripe import StripeGateway
from app.gateways.signatures import hmac_hex

API = "https://api.stripe.com"
SECRET = "whsec_unit"


def gateway(**settings):
    values = dict(database_url="mysql+asyncmy://x/y", stripe_base_url=API, stripe_secret_key="sk_test_k", stripe_webhook_secret=SECRET)
    return StripeGateway(Settings(**(values | settings)))


def payment(**fields):
    values = dict(id=uuid.uuid4(), amount=2500, currency="USD", description="Red Lipstick", gateway_reference="cs_test_1",
                  gateway_payment_id="pi_1", created_at=datetime(2026, 12, 1, 10, 0, 0))
    return Payment(**(values | fields))


def form_of(request) -> dict:
    return {key: values[0] for key, values in parse_qs(request.content.decode()).items()}


@respx.mock
async def test_a_session_is_a_form_with_the_key_login_and_our_payment_id_as_the_idempotency_key():
    route = respx.post(f"{API}/v1/checkout/sessions").respond(json={"id": "cs_test_1", "url": "https://checkout.stripe.com/x"})
    p = payment()

    link = await gateway().create_link(p)

    request = route.calls.last.request
    form = form_of(request)
    assert (link.id, link.url) == ("cs_test_1", "https://checkout.stripe.com/x")
    assert request.headers["content-type"] == "application/x-www-form-urlencoded"
    assert request.headers["idempotency-key"] == str(p.id)
    assert form["mode"] == "payment" and form["client_reference_id"] == str(p.id)
    assert form["line_items[0][price_data][currency]"] == "usd" and form["line_items[0][price_data][unit_amount]"] == "2500"
    assert form["success_url"].endswith("?session_id={CHECKOUT_SESSION_ID}")


@respx.mock
async def test_the_end_time_comes_from_the_payment_so_a_repeat_is_the_same_form():
    route = respx.post(f"{API}/v1/checkout/sessions").respond(json={"id": "cs_test_1", "url": "u"})
    p = payment()

    await gateway().create_link(p)
    first = form_of(route.calls.last.request)
    await gateway().create_link(p)

    assert form_of(route.calls.last.request) == first
    assert int(first["expires_at"]) == int(datetime(2026, 12, 1, 10, 31, tzinfo=UTC).timestamp())  # created + 31 minutes


@pytest.mark.parametrize("status,payment_status,ours", [
    ("complete", "paid", GatewayStatus.PAID),
    ("complete", "unpaid", GatewayStatus.OPEN),  # finished the page, but the money is still on its way
    ("expired", "unpaid", GatewayStatus.EXPIRED),
    ("open", "unpaid", GatewayStatus.OPEN)])
def test_complete_is_only_paid_when_payment_status_is_paid(status, payment_status, ours):
    assert StripeGateway.status_of({"status": status, "payment_status": payment_status}) == ours


@respx.mock
async def test_fetch_state_reads_the_amount_the_currency_and_the_payment_intent_only_when_paid():
    respx.get(f"{API}/v1/checkout/sessions/cs_test_1").respond(json={
        "id": "cs_test_1", "status": "complete", "payment_status": "unpaid", "amount_total": 2500, "currency": "usd",
        "payment_intent": "pi_1"})

    state = await gateway().fetch_state(payment())

    assert (state.status, state.amount_paid, state.currency) == (GatewayStatus.OPEN, 0, "USD")


@respx.mock
async def test_fetch_state_of_a_paid_session():
    respx.get(f"{API}/v1/checkout/sessions/cs_test_1").respond(json={
        "status": "complete", "payment_status": "paid", "amount_total": 2500, "currency": "usd", "payment_intent": "pi_9"})

    state = await gateway().fetch_state(payment())

    assert (state.status, state.amount_paid, state.currency, state.payment_id) == (GatewayStatus.PAID, 2500, "USD", "pi_9")


async def test_no_key_stops_before_any_call():
    with pytest.raises(GatewayError, match="STRIPE_SECRET_KEY is not set"):
        await gateway(stripe_secret_key="").create_link(payment())


@respx.mock
async def test_a_no_from_stripe_and_no_answer():
    respx.post(f"{API}/v1/checkout/sessions").respond(400, json={"error": {"code": "amount_too_small"}})
    with pytest.raises(GatewayError, match="Stripe answered 400.*amount_too_small") as no:
        await gateway().create_link(payment())
    respx.post(f"{API}/v1/checkout/sessions").mock(side_effect=httpx.ConnectTimeout("down"))
    with pytest.raises(GatewayError, match="Stripe did not answer") as silence:
        await gateway().create_link(payment())
    assert (no.value.outcome_unknown, silence.value.outcome_unknown) == (False, True)


def event_body(event_type="checkout.session.completed", session="cs_test_9", event_id="evt_1") -> bytes:
    return json.dumps({"id": event_id, "type": event_type, "data": {"object": {"id": session}}}).encode()


def stripe_header(body: bytes, t: int | None = None, secret=SECRET) -> dict:
    t = int(time.time()) if t is None else t
    return {"stripe-signature": f"t={t},v1={hmac_hex(secret, f'{t}.'.encode() + body)}"}


def test_a_good_call_gives_the_event_and_the_session():
    body = event_body()
    event = gateway().parse_event(body, stripe_header(body))
    assert (event.event_id, event.type, event.reference) == ("evt_1", "checkout.session.completed", "cs_test_9")


@pytest.mark.parametrize("change", ["tampered", "one hour old", "another secret", "no header"])
def test_a_bad_call_is_refused(change):
    body = event_body()
    headers = {"tampered": stripe_header(body), "one hour old": stripe_header(body, t=int(time.time()) - 3600),
               "another secret": stripe_header(body, secret="whsec_other"), "no header": {}}[change]
    if change == "tampered":
        body = body.replace(b"completed", b"completer")
    with pytest.raises(InvalidWebhookError, match="Bad signature"):
        gateway().parse_event(body, headers)


def test_an_event_type_that_we_do_not_use_is_ignored():
    body = event_body(event_type="charge.succeeded")
    assert gateway().parse_event(body, stripe_header(body)) is None


@respx.mock
async def test_a_refund_is_a_form_with_the_payment_intent_and_our_refund_id_as_the_key():
    route = respx.post(f"{API}/v1/refunds").respond(json={"id": "re_1", "status": "succeeded"})

    answer = await gateway().refund(payment(), 1000, "our-refund-id")

    assert form_of(route.calls.last.request) == {"payment_intent": "pi_1", "amount": "1000"}
    assert route.calls.last.request.headers["idempotency-key"] == "our-refund-id"
    assert (answer.id, answer.status) == ("re_1", RefundStatus.PROCESSED)
