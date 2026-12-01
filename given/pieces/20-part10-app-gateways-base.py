"""Our own words for every gateway. The service, the job and the webhook door know only these, never Razorpay or Stripe."""
from abc import ABC, abstractmethod
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum

from app.core.errors import AppError
from app.db.models import Payment, RefundStatus


class GatewayError(AppError):
    status_code = 502  # our service is fine; the gateway behind it said no, or did not answer

    def __init__(self, message: str, outcome_unknown: bool = False):
        super().__init__(message)
        # True when we sent the call and got no answer: then the gateway may have done it.
        # False when it said no, or when we never sent the call: then nothing happened on its side.
        self.outcome_unknown = outcome_unknown


class GatewayStatus(StrEnum):
    OPEN = "OPEN"  # nothing to change yet: the customer has not paid
    PAID = "PAID"
    EXPIRED = "EXPIRED"
    CANCELLED = "CANCELLED"


@dataclass
class GatewayLink:
    id: str  # plink_... or cs_test_...
    url: str  # the address the customer opens


@dataclass
class GatewayState:
    """The truth about one link: its status, how much was paid, in which currency, and the gateway's id of the payment."""
    status: GatewayStatus
    amount_paid: int
    currency: str | None
    payment_id: str | None


@dataclass
class GatewayEvent:
    """A webhook message after its signature was checked: which event, and which link or session it is about.
    Nothing else is read from the body. The truth comes from asking the gateway."""
    event_id: str
    type: str
    reference: str


@dataclass
class GatewayRefund:
    id: str  # rfnd_... or re_...
    status: RefundStatus


class PaymentGateway(ABC):
    # What every gateway must do for ShopNest, in our words. A new gateway is a new class that inherits from this.
    name: str  # RAZORPAY or STRIPE: saved in the payment row, and used in the address of the webhook

    @abstractmethod
    async def create_link(self, payment: Payment) -> GatewayLink: ...

    @abstractmethod
    async def fetch_state(self, payment: Payment) -> GatewayState: ...

    @abstractmethod
    def parse_event(self, raw_body: bytes, headers: Mapping[str, str]) -> GatewayEvent | None: ...

    @abstractmethod
    async def refund(self, payment: Payment, amount: int, refund_key: str) -> GatewayRefund: ...
