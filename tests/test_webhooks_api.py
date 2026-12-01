import json
import time

import pytest
from sqlalchemy import text

from app.gateways.base import GatewayError
from app.gateways.signatures import hmac_hex
from tests.conftest import RAZORPAY_WEBHOOK_SECRET, STRIPE_WEBHOOK_SECRET

pytestmark = pytest.mark.db
PAY = "/api/v1/payments"


async def make(client, key="k1", **extra):
    body = {"order_ref": "ORD-16", "amount": 2500, "gateway": "STRIPE", "currency": "USD"} | extra
    return (await client.post(PAY, json=body, headers={"Idempotency-Key": key, "X-Test-User": "asha"})).json()


async def stripe_call(client, event_id, session, event_type="checkout.session.completed", age=0, tamper=False):
    body = json.dumps({"id": event_id, "type": event_type, "data": {"object": {"id": session}}}).encode()
    t = int(time.time()) - age
    signature = hmac_hex(STRIPE_WEBHOOK_SECRET, f"{t}.".encode() + body)
    if tamper:
        body = body.replace(b"completed", b"completer")
    return await client.post("/webhooks/stripe", content=body, headers={"Stripe-Signature": f"t={t},v1={signature}"})


async def razorpay_call(client, event_id, link, event="payment_link.paid"):
    body = json.dumps({"event": event, "payload": {"payment_link": {"entity": {"id": link}}}}).encode()
    return await client.post("/webhooks/razorpay", content=body, headers={
        "X-Razorpay-Signature": hmac_hex(RAZORPAY_WEBHOOK_SECRET, body), "x-razorpay-event-id": event_id})


async def events_stored(engine):
    async with engine.connect() as connection:
        return (await connection.execute(text("SELECT COUNT(*) FROM webhook_event"))).scalar_one()


async def test_a_signed_completed_is_ignored_while_the_gateway_says_the_money_is_not_there(client, engine):
    payment = await make(client)

    response = await stripe_call(client, "evt_1", payment["gateway_reference"])

    assert (response.status_code, response.text) == (200, "Ignored")
    assert (await client.get(f"{PAY}/{payment['id']}", headers={"X-Test-User": "asha"})).json()["status"] == "PENDING"


async def test_when_the_gateway_says_paid_the_event_moves_the_payment_once(client, stripe, engine):
    payment = await make(client)
    stripe.paid(payment["gateway_reference"], 2500, "USD", "pi_real")

    first = await stripe_call(client, "evt_2", payment["gateway_reference"])
    again = await stripe_call(client, "evt_2", payment["gateway_reference"])

    assert (first.text, again.text) == ("Done", "Seen before") and again.status_code == 200
    got = (await client.get(f"{PAY}/{payment['id']}", headers={"X-Test-User": "asha"})).json()
    assert (got["status"], got["gateway_payment_id"]) == ("PAID", "pi_real") and await events_stored(engine) == 1


@pytest.mark.parametrize("bad", [dict(tamper=True), dict(age=3600)])
async def test_a_changed_body_or_an_old_call_is_400_and_nothing_is_stored(client, engine, bad):
    payment = await make(client)

    response = await stripe_call(client, "evt_3", payment["gateway_reference"], **bad)

    assert (response.status_code, response.text) == (400, "Bad signature") and await events_stored(engine) == 0


async def test_an_event_type_we_do_not_use_is_200_ignored(client):
    payment = await make(client)

    response = await stripe_call(client, "evt_4", payment["gateway_reference"], event_type="charge.succeeded")

    assert (response.status_code, response.text) == (200, "Ignored")


async def test_a_payment_we_do_not_know_is_200_ignored_and_stored(client, engine):
    response = await stripe_call(client, "evt_5", "cs_test_nobody")

    assert (response.status_code, response.text) == (200, "Ignored") and await events_stored(engine) == 1


async def test_when_our_question_to_the_gateway_fails_the_answer_is_5xx_and_the_event_is_not_stored(client, stripe, engine):
    payment = await make(client)
    stripe.fetch_fail = GatewayError("Stripe did not answer: ReadTimeout", outcome_unknown=True)

    response = await stripe_call(client, "evt_6", payment["gateway_reference"])

    assert response.status_code == 502 and await events_stored(engine) == 0  # so Stripe sends it again


async def test_the_razorpay_door_works_the_same_way(client, gateway):
    payment = await make(client, gateway="RAZORPAY", currency="INR", amount=49900)
    gateway.paid(payment["gateway_reference"], 49900, "INR", "pay_9")

    first = await razorpay_call(client, "evt_r1", payment["gateway_reference"])
    again = await razorpay_call(client, "evt_r1", payment["gateway_reference"])

    assert (first.text, again.text) == ("Done", "Seen before")


async def test_an_unknown_gateway_in_the_address_is_400(client):
    response = await client.post("/webhooks/paypal", content=b"{}")

    assert response.status_code == 400


async def test_the_door_needs_no_login_token(client):
    from app.core.security import current_user
    from app.main import app
    del app.dependency_overrides[current_user]  # the real token check, and no token is sent

    response = await stripe_call(client, "evt_7", "cs_test_nobody")

    assert response.status_code == 200
