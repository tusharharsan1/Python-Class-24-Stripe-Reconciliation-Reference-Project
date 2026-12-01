import pytest

from app.db.models import RefundStatus
from app.gateways.base import GatewayError

pytestmark = pytest.mark.db
PAY = "/api/v1/payments"
H = {"X-Test-User": "asha"}


async def paid_stripe_payment(client, stripe, amount=2500):
    created = (await client.post(PAY, json={"order_ref": "ORD-16", "amount": amount, "gateway": "STRIPE", "currency": "USD"},
                                 headers={"Idempotency-Key": "p1", **H})).json()
    stripe.paid(created["gateway_reference"], amount, "USD", "pi_1")
    await client.post(f"{PAY}/{created['id']}/sync", headers=H)
    return created["id"]


async def refund(client, payment_id, key, amount):
    return await client.post(f"{PAY}/{payment_id}/refunds", json={"amount": amount}, headers={"Idempotency-Key": key, **H})


async def payment(client, payment_id):
    return (await client.get(f"{PAY}/{payment_id}", headers=H)).json()


async def test_a_part_twice_with_one_key_and_too_much(client, stripe):
    payment_id = await paid_stripe_payment(client, stripe)

    first, again, too_much = (await refund(client, payment_id, "r-1", 1000), await refund(client, payment_id, "r-1", 1000),
                              await refund(client, payment_id, "r-2", 99999))

    assert (first.status_code, again.status_code, too_much.status_code) == (201, 200, 409)
    assert first.json()["id"] == again.json()["id"] and first.json()["status"] == "PROCESSED"
    assert "Only 1500 is left to refund" in too_much.json()["error"]["message"]
    assert len(stripe.refunds) == 1 and stripe.refunds[0] == (1000, first.json()["id"])  # our refund id is the key
    got = await payment(client, payment_id)
    assert (got["status"], got["refunded_amount"]) == ("PARTIALLY_REFUNDED", 1000)


async def test_everything_back_is_refunded(client, stripe):
    payment_id = await paid_stripe_payment(client, stripe)

    await refund(client, payment_id, "r-1", 1000)
    await refund(client, payment_id, "r-2", 1500)

    got = await payment(client, payment_id)
    assert (got["status"], got["refunded_amount"]) == ("REFUNDED", 2500)


async def test_the_same_key_with_another_amount_is_409(client, stripe):
    payment_id = await paid_stripe_payment(client, stripe)
    await refund(client, payment_id, "r-1", 1000)

    assert (await refund(client, payment_id, "r-1", 500)).status_code == 409


async def test_a_payment_that_was_never_paid_cannot_be_refunded(client):
    created = (await client.post(PAY, json={"order_ref": "ORD-1", "amount": 49900}, headers={"Idempotency-Key": "p1", **H})).json()

    response = await refund(client, created["id"], "r-1", 100)

    assert response.status_code == 409 and "This one is PENDING" in response.json()["error"]["message"]


async def test_a_clear_no_is_a_failed_refund_and_nothing_is_booked(client, stripe):
    payment_id = await paid_stripe_payment(client, stripe)
    stripe.refund_fail = GatewayError("Stripe answered 400: charge_already_refunded")

    response = await refund(client, payment_id, "r-1", 1000)

    listed = (await client.get(f"{PAY}/{payment_id}/refunds", headers=H)).json()
    assert response.status_code == 502 and listed[0]["status"] == "FAILED"
    assert (await payment(client, payment_id))["refunded_amount"] == 0


async def test_silence_leaves_the_refund_pending_for_a_person_to_check(client, stripe):
    payment_id = await paid_stripe_payment(client, stripe)
    stripe.refund_fail = GatewayError("Stripe did not answer: ReadTimeout", outcome_unknown=True)

    response = await refund(client, payment_id, "r-1", 1000)

    listed = (await client.get(f"{PAY}/{payment_id}/refunds", headers=H)).json()
    assert response.status_code == 502 and listed[0]["status"] == "PENDING" and "ReadTimeout" in listed[0]["failure_reason"]


async def test_a_pending_answer_from_the_gateway_is_booked(client, stripe):
    payment_id = await paid_stripe_payment(client, stripe)
    stripe.refund_status = RefundStatus.PENDING

    response = await refund(client, payment_id, "r-1", 1000)

    assert response.json()["status"] == "PENDING" and (await payment(client, payment_id))["refunded_amount"] == 1000


async def test_another_users_payment_is_404(client, stripe):
    payment_id = await paid_stripe_payment(client, stripe)

    response = await client.post(f"{PAY}/{payment_id}/refunds", json={"amount": 100},
                                 headers={"Idempotency-Key": "r-1", "X-Test-User": "ravi"})

    assert response.status_code == 404
