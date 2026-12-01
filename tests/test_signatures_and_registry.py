import subprocess

import pytest

from app.core.errors import UnknownGatewayError
from app.gateways.registry import GatewayRegistry
from app.gateways.signatures import hmac_hex, parse_stripe_header, razorpay_matches, stripe_matches
from tests.conftest import FakeRazorpay, FakeStripe

NOW = 1_800_000_000


def test_our_hmac_is_the_same_as_openssl():
    body = '{"event":"payment_link.paid","amount_paid":49900}'
    openssl = subprocess.run(["openssl", "dgst", "-sha256", "-hmac", "demo-secret"], input=body.encode(),
                             capture_output=True, check=True).stdout.decode().split()[-1]
    assert hmac_hex("demo-secret", body.encode()) == openssl
    assert openssl.startswith("0e223eba")  # the code students see in the class


@pytest.mark.parametrize("header,parsed", [
    ("t=12,v1=aa", (12, ["aa"])),
    ("t=12,v1=aa,v0=bb,v1=cc", (12, ["aa", "cc"])),  # every v1 counts, v0 is not signed with our secret
    (" t=12 , v1=aa ", (12, ["aa"])),
    ("v1=aa", None), ("t=12", None), ("t=x,v1=aa", None), ("", None), (None, None)])
def test_the_stripe_header_is_split_into_the_time_and_the_v1_signatures(header, parsed):
    assert parse_stripe_header(header) == parsed


def header(body: bytes, t=NOW, secret="s"):
    return f"t={t},v1={hmac_hex(secret, f'{t}.'.encode() + body)}"


def test_stripe_one_matching_v1_is_enough():
    body = b"{}"
    assert stripe_matches("s", body, f"t={NOW},v1={'0' * 64}," + header(body).split(",")[1], NOW, 300)


@pytest.mark.parametrize("age,ok", [(0, True), (300, True), (301, False), (-301, False)])
def test_stripe_the_time_must_be_within_five_minutes(age, ok):
    body = b"{}"
    assert stripe_matches("s", body, header(body, t=NOW - age), NOW, 300) is ok


def test_stripe_with_no_secret_nothing_matches():
    assert not stripe_matches("", b"{}", header(b"{}", secret=""), NOW, 300)


def test_razorpay_signs_only_the_body():
    assert razorpay_matches("s", b"{}", hmac_hex("s", b"{}"))
    assert not razorpay_matches("s", b"{} ", hmac_hex("s", b"{}"))  # one more space: other bytes, other code
    assert not razorpay_matches("", b"{}", hmac_hex("", b"{}"))


def test_the_registry_gives_the_gateway_by_name_in_any_case():
    registry = GatewayRegistry([FakeRazorpay(), FakeStripe()])
    assert registry.get("stripe").name == "STRIPE" and registry.get("RAZORPAY").name == "RAZORPAY"


@pytest.mark.parametrize("name", ["PAYPAL", None, ""])
def test_an_unknown_gateway_is_a_400_with_the_names_that_exist(name):
    with pytest.raises(UnknownGatewayError, match=r"Use one of \['RAZORPAY', 'STRIPE'\]") as raised:
        GatewayRegistry([FakeRazorpay(), FakeStripe()]).get(name)
    assert raised.value.status_code == 400
