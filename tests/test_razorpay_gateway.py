import base64
import json
import uuid

import httpx
import pytest
import respx

from app.core.config import Settings
from app.core.errors import InvalidWebhookError
from app.db.models import Payment, RefundStatus
from app.gateways.base import GatewayError, GatewayStatus
from app.gateways.razorpay import RazorpayGateway
from app.gateways.signatures import hmac_hex

API = "https://api.razorpay.com"
SECRET = "rzp_webhook_secret"


def gateway(**settings):
    values = dict(database_url="mysql+asyncmy://x/y", razorpay_base_url=API, razorpay_key_id="rzp_test_k", razorpay_key_secret="s3cret",
                  razorpay_webhook_secret=SECRET)
    return RazorpayGateway(Settings(**(values | settings)))


def payment(**fields):
    values = dict(id=uuid.uuid4(), amount=49900, currency="INR", description="Red Lipstick", gateway_reference="plink_1",
                  gateway_payment_id="pay_1")
    return Payment(**(values | fields))


@respx.mock
async def test_the_call_sends_the_fields_of_the_curl_with_the_login_and_reads_the_link():
    route = respx.post(f"{API}/v1/payment_links").respond(json={"id": "plink_1", "short_url": "https://rzp.io/rzp/x"})
    p = payment()

    link = await gateway().create_link(p)

    sent = json.loads(route.calls.last.request.content)
    assert (link.id, link.url) == ("plink_1", "https://rzp.io/rzp/x")
    assert sent["amount"] == 49900 and sent["reference_id"] == str(p.id) and sent["callback_method"] == "get"
    assert route.calls.last.request.headers["authorization"] == "Basic " + base64.b64encode(b"rzp_test_k:s3cret").decode()


@respx.mock
async def test_a_no_from_razorpay_becomes_a_gateway_error_with_the_reason_and_a_known_outcome():
    respx.post(f"{API}/v1/payment_links").respond(400, json={"error": {"description": "expire_by: at least 15 minutes"}})

    with pytest.raises(GatewayError, match="Razorpay answered 400.*15 minutes") as raised:
        await gateway().create_link(payment())
    assert raised.value.outcome_unknown is False


@respx.mock
async def test_no_answer_becomes_a_gateway_error_whose_outcome_is_unknown():
    respx.post(f"{API}/v1/payment_links").mock(side_effect=httpx.ReadTimeout("slow"))

    with pytest.raises(GatewayError, match="did not answer: ReadTimeout") as raised:
        await gateway().create_link(payment())
    assert raised.value.outcome_unknown is True


async def test_missing_keys_stop_before_any_call():
    with pytest.raises(GatewayError, match="are not set"):
        await gateway(razorpay_key_id="", razorpay_key_secret="").create_link(payment())


@pytest.mark.parametrize("word,ours", [("paid", GatewayStatus.PAID), ("expired", GatewayStatus.EXPIRED),
                                       ("cancelled", GatewayStatus.CANCELLED), ("created", GatewayStatus.OPEN),
                                       ("partially_paid", GatewayStatus.OPEN)])
def test_razorpays_words_become_ours(word, ours):
    assert RazorpayGateway.status_of(word) == ours


@respx.mock
async def test_fetch_state_reads_the_status_the_amount_paid_and_the_captured_payment():
    respx.get(f"{API}/v1/payment_links/plink_1").respond(json={
        "id": "plink_1", "status": "paid", "amount": 49900, "amount_paid": 49900, "currency": "INR",
        "payments": [{"payment_id": "pay_failed", "status": "failed"}, {"payment_id": "pay_ok", "status": "captured"}]})

    state = await gateway().fetch_state(payment())

    assert (state.status, state.amount_paid, state.currency, state.payment_id) == (GatewayStatus.PAID, 49900, "INR", "pay_ok")


def signed(body: bytes, secret=SECRET):
    return {"x-razorpay-signature": hmac_hex(secret, body), "x-razorpay-event-id": "evt_1"}


def test_a_good_signature_gives_the_event_and_the_link():
    body = json.dumps({"event": "payment_link.paid", "payload": {"payment_link": {"entity": {"id": "plink_9"}}}}).encode()

    event = gateway().parse_event(body, signed(body))

    assert (event.event_id, event.type, event.reference) == ("evt_1", "payment_link.paid", "plink_9")


@pytest.mark.parametrize("headers", [{"x-razorpay-event-id": "evt_1"}, {"x-razorpay-signature": "00" * 32, "x-razorpay-event-id": "e"}])
def test_a_missing_or_wrong_signature_is_refused(headers):
    with pytest.raises(InvalidWebhookError, match="Bad signature"):
        gateway().parse_event(b'{"event":"payment_link.paid"}', headers)


def test_a_body_changed_after_signing_is_refused():
    body = b'{"event":"payment_link.paid","payload":{"payment_link":{"entity":{"id":"plink_9"}}}}'
    with pytest.raises(InvalidWebhookError):
        gateway().parse_event(body.replace(b"paid", b"paie"), signed(body))


def test_no_webhook_secret_trusts_nobody():
    body = b"{}"
    with pytest.raises(InvalidWebhookError):
        gateway(razorpay_webhook_secret="").parse_event(body, signed(body, secret=""))


def test_a_signed_event_with_no_payment_link_is_not_for_us():
    body = b'{"event":"payment.captured","payload":{"payment":{"entity":{"id":"pay_1"}}}}'
    assert gateway().parse_event(body, signed(body)) is None


@respx.mock
@pytest.mark.parametrize("word,ours", [("processed", RefundStatus.PROCESSED), ("pending", RefundStatus.PENDING),
                                       ("failed", RefundStatus.FAILED)])
async def test_a_refund_goes_to_the_payment_with_our_refund_id_as_the_receipt(word, ours):
    route = respx.post(f"{API}/v1/payments/pay_1/refund").respond(json={"id": "rfnd_1", "status": word})

    answer = await gateway().refund(payment(), 1000, "our-refund-id")

    assert json.loads(route.calls.last.request.content) == {"amount": 1000, "receipt": "our-refund-id"}
    assert (answer.id, answer.status) == ("rfnd_1", ours)
