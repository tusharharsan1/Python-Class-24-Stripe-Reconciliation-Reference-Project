import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class CreatePaymentRequest(BaseModel):
    order_ref: str = Field(min_length=1, max_length=64)
    amount: int = Field(ge=100)  # the smallest unit of the currency: paise for INR, cents for USD
    description: str | None = Field(default=None, max_length=255)
    # Optional, so a caller from last week keeps working: no gateway is Razorpay, no currency is INR.
    gateway: str | None = Field(default=None, max_length=20)
    currency: str | None = Field(default=None, pattern=r"^[A-Za-z]{3}$")

    @property
    def gateway_name(self) -> str:
        return self.gateway.strip().upper() if self.gateway and self.gateway.strip() else "RAZORPAY"

    @property
    def currency_code(self) -> str:
        return self.currency.upper() if self.currency else "INR"


class PaymentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    order_ref: str
    amount: int
    currency: str
    status: str
    gateway: str
    gateway_reference: str | None
    gateway_payment_id: str | None
    payment_url: str | None
    failure_reason: str | None
    refunded_amount: int
    created_at: datetime


class RefundRequest(BaseModel):
    amount: int = Field(ge=1)  # in the smallest unit, like the payment


class RefundOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    payment_id: uuid.UUID
    amount: int
    status: str
    gateway_refund_id: str | None
    failure_reason: str | None
    created_at: datetime
