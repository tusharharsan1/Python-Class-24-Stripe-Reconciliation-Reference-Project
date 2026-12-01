import asyncio
import subprocess
import sys
from typing import Annotated

import httpx
import pytest
from fastapi import Header
from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL, make_url
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.core.config import Settings, settings
from app.core.security import current_user
from app.db.database import get_db
from app.db.models import RefundStatus
from app.gateways.base import GatewayError, GatewayLink, GatewayRefund, GatewayState, GatewayStatus
from app.gateways.razorpay import RazorpayGateway
from app.gateways.registry import GatewayRegistry
from app.gateways.stripe import StripeGateway
from app.main import app
from app.repositories.payment_repository import PaymentRepository
from app.repositories.webhook_event_repository import WebhookEventRepository
from app.services.payment_service import PaymentService

STRIPE_WEBHOOK_SECRET = "whsec_test_secret"
RAZORPAY_WEBHOOK_SECRET = "razorpay_test_webhook_secret"
TEST_SETTINGS = dict(database_url="mysql+asyncmy://x/y", razorpay_base_url="https://api.razorpay.com",
                     stripe_base_url="https://api.stripe.com", razorpay_key_id="rzp_test_k", razorpay_key_secret="s3cret",
                     stripe_secret_key="sk_test_k", stripe_webhook_secret=STRIPE_WEBHOOK_SECRET,
                     razorpay_webhook_secret=RAZORPAY_WEBHOOK_SECRET)


class Scripted:
    """Plays the gateway calls in the tests (a link, the state, a refund), or fails when told to.
    The signature check of the webhook (parse_event) is the REAL one of the gateway class."""
    prefix = "x_"

    def script(self):
        self.calls, self.fail_with, self.delay = 0, None, 0.0
        self.states: dict[str, GatewayState] = {}  # reference -> what the gateway says now
        self.fetch_fail: GatewayError | None = None
        self.refunds: list[tuple[int, str]] = []
        self.refund_status, self.refund_fail = RefundStatus.PROCESSED, None

    async def create_link(self, payment):
        self.calls += 1
        await asyncio.sleep(self.delay)
        if self.fail_with:
            raise GatewayError(self.fail_with)
        return GatewayLink(f"{self.prefix}test{self.calls}", f"https://pay.example/{self.prefix}test{self.calls}")

    async def fetch_state(self, payment):
        if self.fetch_fail:
            raise self.fetch_fail
        return self.states.get(payment.gateway_reference, GatewayState(GatewayStatus.OPEN, 0, None, None))

    def paid(self, reference, amount, currency, payment_id="pay_1"):
        self.states[reference] = GatewayState(GatewayStatus.PAID, amount, currency, payment_id)

    async def refund(self, payment, amount, refund_key):
        if self.refund_fail:
            raise self.refund_fail
        self.refunds.append((amount, refund_key))
        return GatewayRefund(f"rf_{len(self.refunds)}", self.refund_status)


class FakeRazorpay(Scripted, RazorpayGateway):
    prefix = "plink_"

    def __init__(self):
        RazorpayGateway.__init__(self, Settings(**TEST_SETTINGS))
        self.script()


class FakeStripe(Scripted, StripeGateway):
    prefix = "cs_test_"

    def __init__(self):
        StripeGateway.__init__(self, Settings(**TEST_SETTINGS))
        self.script()


@pytest.fixture(scope="session")
def test_database_url():
    """Once per run: an empty test database, with the tables made by our own migrations."""
    real = make_url(settings.database_url)
    name = f"{real.database}_test"
    admin = create_engine(URL.create("mysql+pymysql", real.username, real.password, real.host, real.port))
    with admin.begin() as connection:
        connection.execute(text(f"DROP DATABASE IF EXISTS {name}"))
        connection.execute(text(f"CREATE DATABASE {name}"))
    admin.dispose()
    subprocess.run([sys.executable, "-m", "alembic", "-x", f"db={name}", "upgrade", "head"], check=True)
    return real.set(database=name)


@pytest.fixture
async def engine(test_database_url):
    engine = create_async_engine(test_database_url, poolclass=NullPool)
    async with engine.begin() as connection:
        database = (await connection.execute(text("SELECT DATABASE()"))).scalar_one()
        assert database.endswith("_test"), f"this test deletes every row, so it must run on a test database, not on {database}"
        for table in ("refund", "webhook_event", "payment"):
            await connection.execute(text(f"DELETE FROM {table}"))
    yield engine
    await engine.dispose()


@pytest.fixture
def sessions(engine):
    return async_sessionmaker(engine, expire_on_commit=False)


@pytest.fixture
def gateways():
    return GatewayRegistry([FakeRazorpay(), FakeStripe()])


@pytest.fixture
def gateway(gateways):
    return gateways.get("RAZORPAY")


@pytest.fixture
def stripe(gateways):
    return gateways.get("STRIPE")


@pytest.fixture
async def client(sessions, gateways):
    """The payment service in the same process, a real MySQL under it, scripted gateways, and a user from a test header."""

    async def get_test_db():
        async with sessions() as session:
            yield session

    async def test_user(x_test_user: Annotated[str, Header()] = "asha"):
        return {"sub": x_test_user, "role": "CUSTOMER"}

    app.dependency_overrides[get_db] = get_test_db
    app.dependency_overrides[current_user] = test_user
    app.state.gateways = gateways
    app.state.service_for = lambda session: PaymentService(PaymentRepository(session), gateways,
                                                           WebhookEventRepository(session))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        yield client
    app.dependency_overrides.clear()
