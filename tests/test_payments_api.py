import asyncio

import pytest
from sqlalchemy import text

pytestmark = pytest.mark.db
PAY = "/api/v1/payments"
BODY = {"order_ref": "ORD-1", "amount": 49900}


async def pay(client, key="k1", body=BODY, user="asha"):
    return await client.post(PAY, json=body, headers={"Idempotency-Key": key, "X-Test-User": user})


async def test_a_new_payment_is_201_pending_with_a_link(client):
    response = await pay(client)

    assert response.status_code == 201
    assert response.json()["status"] == "PENDING" and response.json()["gateway_reference"] == "plink_test1"


async def test_the_same_key_gives_the_same_payment_with_200_and_no_second_link(client, gateway):
    first, second = await pay(client), await pay(client)

    assert (first.status_code, second.status_code) == (201, 200)
    assert first.json()["id"] == second.json()["id"] and gateway.calls == 1


async def test_the_same_key_with_another_amount_is_409(client):
    await pay(client)

    response = await pay(client, body={"order_ref": "ORD-1", "amount": 99900})

    assert response.status_code == 409 and "already used" in response.json()["error"]["message"]


async def test_the_same_key_for_two_users_is_two_payments(client):
    asha, ravi = await pay(client, user="asha"), await pay(client, user="ravi")

    assert (asha.status_code, ravi.status_code) == (201, 201) and asha.json()["id"] != ravi.json()["id"]


async def test_ten_requests_with_one_key_at_the_same_moment_make_one_row_and_one_link(client, gateway, engine):
    gateway.delay = 0.05
    answers = await asyncio.gather(*[pay(client, key="race") for _ in range(10)])

    async with engine.connect() as connection:
        rows = (await connection.execute(text("SELECT COUNT(*) FROM payment"))).scalar_one()
    assert sorted(a.status_code for a in answers) == [200] * 9 + [201]
    assert rows == 1 and gateway.calls == 1


async def test_a_gateway_no_is_502_and_a_saved_failed_row(client, gateway, engine):
    gateway.fail_with = "Razorpay answered 400: expire_by"

    response = await pay(client)

    async with engine.connect() as connection:
        status, reason = (await connection.execute(text("SELECT status, failure_reason FROM payment"))).one()
    assert response.status_code == 502 and status == "FAILED" and "expire_by" in reason


async def test_another_users_payment_is_not_found(client):
    created = (await pay(client, user="asha")).json()

    response = await client.get(f"{PAY}/{created['id']}", headers={"X-Test-User": "ravi"})

    assert response.status_code == 404


@pytest.mark.parametrize("body", [{"order_ref": "ORD-1", "amount": 99}, {"order_ref": "ORD-1", "amount": 4.35}, {"order_ref": "", "amount": 49900}])
async def test_a_bad_body_is_422(client, body):
    assert (await pay(client, body=body)).status_code == 422


async def test_the_key_is_needed(client):
    response = await client.post(PAY, json=BODY, headers={"X-Test-User": "asha"})

    assert response.status_code == 422 and response.json()["detail"][0]["loc"] == ["header", "idempotency-key"]


async def test_the_callback_changes_nothing(client):
    created = (await pay(client)).json()

    await client.get(f"{PAY}/callback", params={"razorpay_payment_link_status": "paid", "razorpay_payment_link_reference_id": created["id"]})

    assert (await client.get(f"{PAY}/{created['id']}", headers={"X-Test-User": "asha"})).json()["status"] == "PENDING"


async def test_without_a_gateway_it_is_razorpay_in_inr(client):
    created = (await pay(client)).json()

    assert (created["gateway"], created["currency"]) == ("RAZORPAY", "INR")


async def test_a_stripe_payment_in_dollars_goes_to_stripe(client, gateway, stripe):
    response = await pay(client, body={"order_ref": "ORD-14", "amount": 2500, "gateway": "stripe", "currency": "usd"})

    assert response.status_code == 201
    assert (response.json()["gateway"], response.json()["currency"]) == ("STRIPE", "USD")
    assert response.json()["gateway_reference"] == "cs_test_test1" and (gateway.calls, stripe.calls) == (0, 1)


async def test_an_unknown_gateway_is_400_and_nothing_is_saved(client, engine):
    response = await pay(client, body={"order_ref": "ORD-13", "amount": 2500, "gateway": "PAYPAL"})

    async with engine.connect() as connection:
        rows = (await connection.execute(text("SELECT COUNT(*) FROM payment"))).scalar_one()
    assert response.status_code == 400 and "Use one of ['RAZORPAY', 'STRIPE']" in response.json()["error"]["message"]
    assert rows == 0


async def test_the_same_key_with_another_gateway_is_409(client):
    await pay(client, body={"order_ref": "ORD-1", "amount": 49900})

    response = await pay(client, body={"order_ref": "ORD-1", "amount": 49900, "gateway": "STRIPE", "currency": "INR"})

    assert response.status_code == 409


async def test_the_sync_door_asks_the_gateway_and_follows(client, gateway):
    created = (await pay(client)).json()
    gateway.paid(created["gateway_reference"], 49900, "INR", "pay_X")

    synced = await client.post(f"{PAY}/{created['id']}/sync", headers={"X-Test-User": "asha"})

    assert synced.status_code == 200
    assert (synced.json()["status"], synced.json()["gateway_payment_id"]) == ("PAID", "pay_X")


async def test_the_sync_door_of_another_user_is_404(client):
    created = (await pay(client, user="asha")).json()

    assert (await client.post(f"{PAY}/{created['id']}/sync", headers={"X-Test-User": "ravi"})).status_code == 404
