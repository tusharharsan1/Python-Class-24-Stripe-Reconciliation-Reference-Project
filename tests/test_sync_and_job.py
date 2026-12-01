import asyncio
import logging

import pytest
from sqlalchemy import text

from app.db.models import PaymentStatus
from app.gateways.base import GatewayError, GatewayState, GatewayStatus
from app.repositories.payment_repository import PaymentRepository
from app.repositories.webhook_event_repository import WebhookEventRepository
from app.services.payment_service import PaymentService
from app.services.reconciliation_job import ReconciliationJob

pytestmark = pytest.mark.db
PAY = "/api/v1/payments"


async def make(client, key, body):
    return (await client.post(PAY, json=body, headers={"Idempotency-Key": key, "X-Test-User": "asha"})).json()


async def status_of(engine, payment_id):
    async with engine.connect() as connection:
        return (await connection.execute(text("SELECT status, version FROM payment WHERE id = :id"),
                                         {"id": payment_id.replace("-", "")})).one()


async def age_every_payment(engine):
    # MySQL DATETIME keeps whole seconds and rounds, so a payment made a moment ago can look half a second in the future.
    async with engine.begin() as connection:
        await connection.execute(text("UPDATE payment SET created_at = created_at - INTERVAL 1 MINUTE"))


def service_maker(gateways):
    return lambda session: PaymentService(PaymentRepository(session), gateways, WebhookEventRepository(session))


async def sync_now(sessions, gateways, payment_id):
    async with sessions() as session:
        service = PaymentService(PaymentRepository(session), gateways, WebhookEventRepository(session))
        return await service.sync(await service.repo.by_id(__import__("uuid").UUID(payment_id)))


@pytest.mark.parametrize("state,expected", [
    (GatewayState(GatewayStatus.PAID, 49900, "INR", "pay_1"), "PAID"),
    (GatewayState(GatewayStatus.PAID, 100, "INR", "pay_1"), "PENDING"),  # 1 rupee must never open an order of 499
    (GatewayState(GatewayStatus.PAID, 49900, "USD", "pay_1"), "PENDING"),  # the same number in another currency
    (GatewayState(GatewayStatus.EXPIRED, 0, None, None), "EXPIRED"),
    (GatewayState(GatewayStatus.CANCELLED, 0, None, None), "CANCELLED"),
    (GatewayState(GatewayStatus.OPEN, 0, None, None), "PENDING")])
async def test_apply_moves_only_along_the_arrows_and_paid_needs_the_right_amount(client, sessions, gateways, gateway,
                                                                                  state, expected):
    created = await make(client, "k1", {"order_ref": "ORD-1", "amount": 49900})
    gateway.states[created["gateway_reference"]] = state

    payment = await sync_now(sessions, gateways, created["id"])

    assert payment.status == expected


async def test_a_payment_that_is_not_pending_is_not_asked_about(client, sessions, gateways, gateway):
    created = await make(client, "k1", {"order_ref": "ORD-1", "amount": 49900})
    gateway.paid(created["gateway_reference"], 49900, "INR")
    await sync_now(sessions, gateways, created["id"])
    gateway.fetch_fail = GatewayError("must not be called")

    assert (await sync_now(sessions, gateways, created["id"])).status == "PAID"


async def test_the_job_heals_both_gateways_and_one_bad_payment_does_not_stop_the_others(client, sessions, gateways,
                                                                                         gateway, stripe, engine, caplog):
    rz = await make(client, "k1", {"order_ref": "ORD-1", "amount": 49900})
    st = await make(client, "k2", {"order_ref": "ORD-2", "amount": 2500, "gateway": "STRIPE", "currency": "USD"})
    open_one = await make(client, "k3", {"order_ref": "ORD-3", "amount": 49900})
    gateway.paid(rz["gateway_reference"], 49900, "INR")
    stripe.paid(st["gateway_reference"], 2500, "USD", "pi_1")
    original = gateway.fetch_state

    async def one_fails(payment):
        if payment.gateway_reference == open_one["gateway_reference"]:
            raise GatewayError("Razorpay did not answer: ReadTimeout", outcome_unknown=True)
        return await original(payment)
    gateway.fetch_state = one_fails
    await age_every_payment(engine)

    with caplog.at_level(logging.INFO, logger="uvicorn.error"):
        asked = await ReconciliationJob(sessions, service_maker(gateways), min_age_minutes=0).run()

    assert asked == 3
    assert [(await status_of(engine, p["id"]))[0] for p in (rz, st, open_one)] == ["PAID", "PAID", "PENDING"]
    assert "Could not check payment" in caplog.text
    assert "Reconciliation: asked the gateway about 3 waiting payments" in caplog.text


async def test_the_job_waits_for_young_payments(client, sessions, gateways, gateway):
    created = await make(client, "k1", {"order_ref": "ORD-1", "amount": 49900})
    gateway.paid(created["gateway_reference"], 49900, "INR")

    assert await ReconciliationJob(sessions, service_maker(gateways), min_age_minutes=10).run() == 0


async def test_two_writers_on_one_row_the_second_reads_the_winner(client, sessions, gateways, gateway, engine, caplog):
    created = await make(client, "k1", {"order_ref": "ORD-1", "amount": 49900})
    gateway.paid(created["gateway_reference"], 49900, "INR", "pay_W")
    original = gateway.fetch_state
    both_asked = asyncio.Event()
    waiting = []

    async def slow_answer(payment):
        state = await original(payment)
        waiting.append(1)
        if len(waiting) == 2:
            both_asked.set()
        await both_asked.wait()  # both writers read version 1 and asked, before either one saves
        return state
    gateway.fetch_state = slow_answer

    with caplog.at_level(logging.INFO, logger="uvicorn.error"):
        first, second = await asyncio.gather(sync_now(sessions, gateways, created["id"]),
                                             sync_now(sessions, gateways, created["id"]))

    assert first.status == second.status == "PAID"
    assert await status_of(engine, created["id"]) == ("PAID", 3)  # 1 at insert, 2 PENDING, 3 PAID: one write won
    assert "was changed by somebody else first" in caplog.text
