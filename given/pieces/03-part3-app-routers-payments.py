import logging
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import current_user
from app.db.database import get_db
from app.repositories.payment_repository import PaymentRepository
from app.schemas.payment import CreatePaymentRequest, PaymentOut
from app.services.payment_service import PaymentService

log = logging.getLogger("uvicorn.error")
router = APIRouter(prefix="/payments", tags=["payments"])


def get_payment_service(request: Request, db: AsyncSession = Depends(get_db)) -> PaymentService:
    return PaymentService(PaymentRepository(db), request.app.state.gateway)


# The customer's browser comes back here after paying. Anyone can type this address, so it never changes a status.
# It comes before /{payment_id}: the first route that matches wins.
@router.get("/callback")
async def callback(request: Request):
    log.info("The browser came back from the gateway with %s. Not trusted.", dict(request.query_params))
    return {"message": "Thank you. We are checking your payment. Ask GET /api/v1/payments/{id} for the status."}


# 201 for a new payment, 200 when the same Idempotency-Key came again.
@router.post("", response_model=PaymentOut, status_code=201)
async def create_payment(body: CreatePaymentRequest, response: Response,
                         idempotency_key: Annotated[str, Header(min_length=1, max_length=100)],
                         user: dict = Depends(current_user),
                         service: PaymentService = Depends(get_payment_service)):
    payment, created = await service.create(user["sub"], idempotency_key, body)
    if not created:
        response.status_code = 200
    return payment


@router.get("/{payment_id}", response_model=PaymentOut)
async def get_payment(payment_id: uuid.UUID, user: dict = Depends(current_user),
                      service: PaymentService = Depends(get_payment_service)):
    return await service.get(user["sub"], payment_id)


# We ask the gateway what happened, and our payment follows.
@router.post("/{payment_id}/sync", response_model=PaymentOut)
async def sync_payment(payment_id: uuid.UUID, user: dict = Depends(current_user),
                       service: PaymentService = Depends(get_payment_service)):
    return await service.sync(await service.get(user["sub"], payment_id))
