import asyncio
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.exc import StaleDataError

from app.core.config import settings
from app.core.errors import AppError
from app.core.handlers import handle_app_error, handle_changed_at_the_same_moment
from app.db.database import SessionLocal, engine, get_db
from app.gateways.razorpay import RazorpayGateway
from app.gateways.registry import GatewayRegistry
from app.gateways.stripe import StripeGateway
from app.repositories.payment_repository import PaymentRepository
from app.repositories.webhook_event_repository import WebhookEventRepository
from app.routers import payments, webhooks
from app.services.payment_service import PaymentService
from app.services.reconciliation_job import ReconciliationJob


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Every gateway, made once. A third gateway is one more class here, and nothing else changes.
    gateways = GatewayRegistry([RazorpayGateway(settings), StripeGateway(settings)])

    def service_for(session: AsyncSession) -> PaymentService:
        # The one place that builds the payment service: the doors and the job all get it from here.
        return PaymentService(PaymentRepository(session), gateways, WebhookEventRepository(session))

    app.state.gateways, app.state.service_for = gateways, service_for
    job = None
    if settings.reconcile_interval_seconds > 0:  # the job runs in the background, next to the requests
        reconciliation = ReconciliationJob(SessionLocal, service_for, settings.reconcile_min_age_minutes)
        job = asyncio.create_task(reconciliation.every(settings.reconcile_interval_seconds))
    yield
    if job:
        job.cancel()
    await app.state.gateways.close()
    await engine.dispose()


app = FastAPI(title="ShopNest payment service", lifespan=lifespan)
app.add_exception_handler(AppError, handle_app_error)
app.add_exception_handler(StaleDataError, handle_changed_at_the_same_moment)  # two writers on one row: 409
app.include_router(payments.router, prefix="/api/v1")
app.include_router(webhooks.router)  # /webhooks/razorpay and /webhooks/stripe: called by the gateways, with no token


@app.get("/health")
async def health(db: AsyncSession = Depends(get_db)):
    await db.execute(text("SELECT 1"))
    return {"status": "ok", "database": "up"}
