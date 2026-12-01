"""A Stripe webhook door, written the way a first try often looks. It has bugs.
Give it to a reviewer (a person, or a coding agent) and ask: "List every security bug and every correctness bug."
This file is NOT part of the app: nothing imports it. The list of bugs is at the end."""
import hashlib
import hmac
import json
import os

from fastapi import APIRouter, Request

router = APIRouter()
SECRET = os.environ.get("STRIPE_WEBHOOK_SECRET")


@router.post("/webhooks/stripe-first-try")
async def receive(request: Request):
    event = await request.json()
    again = json.dumps(event)

    signature = request.headers["stripe-signature"].split(",")[1][3:]
    expected = hmac.new(SECRET.encode(), again.encode(), hashlib.sha256).hexdigest()
    if signature != expected:
        return {"status": 400}

    if event["type"] == "checkout.session.completed":
        session = event["data"]["object"]
        await mark_paid(session["id"], session["amount_total"])
    return {"status": 200}


async def mark_paid(session_id: str, amount: int) -> None:
    """Sets the payment of this session to PAID with this amount."""


# The bugs:
#  1. It parses the body and writes it again, and checks the signature on the new text. The bytes are not the same any
#     more (spaces, the order of the fields), so a real call fails. Check the signature on the raw bytes first:
#     await request.body(), and parse after that.
#  2. The signature is made from the body only. Stripe signs the time, a dot, and the body.
#  3. It compares with != : not constant time. Use hmac.compare_digest.
#  4. It never looks at the time in the header: an old copy of a real call works for ever. Refuse a call that is too old.
#  5. It marks the payment PAID when the event says "completed". For a slow payment method, completed is not paid:
#     payment_status must be "paid". Better still: do not decide from the body at all (bug 6).
#  6. It trusts the amount in the body. Ask the gateway, and compare the amount and the currency with our own.
#  7. It does not look at the event id: the same event twice is handled twice.
#  8. No secret set (None) is not checked: SECRET.encode() crashes with a 500 for every call, which makes Stripe send
#     everything again and again. (Also: a bad signature answers {"status": 400} with the HTTP status 200, and a header
#     with the v1 entry first, or with no comma, breaks the split.)
