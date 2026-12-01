"""Is this webhook call really from the gateway? Both gateways sign their calls with HMAC SHA256 and a shared secret.
The signature is made from the EXACT bytes of the body, so we check the raw bytes, before any JSON parsing."""
import hashlib
import hmac


def hmac_hex(secret: str, message: bytes) -> str:
    """HMAC SHA256 of a message with a secret, as lower-case hex. The same message and secret always give the same code."""
    return hmac.new(secret.encode(), message, hashlib.sha256).hexdigest()


def razorpay_matches(secret: str, raw_body: bytes, signature: str | None) -> bool:
    """Razorpay: the header X-Razorpay-Signature is the HMAC of the raw body. Razorpay sends no time,
    so a replay is stopped by the event id, not here."""
    if not secret or not signature:
        return False  # no secret is set, so nobody can be trusted
    return hmac.compare_digest(hmac_hex(secret, raw_body), signature)


def parse_stripe_header(header: str | None) -> tuple[int, list[str]] | None:
    """Splits  t=1700000000,v1=3f8a...,v0=...  into the time and every v1 signature.
    Other entries are not signed with our secret: we skip them. None when there is no time or no v1."""
    if not header:
        return None
    timestamp, signatures = None, []
    for part in header.split(","):
        key, _, value = part.strip().partition("=")
        if key == "t":
            if not value.isdigit():
                return None
            timestamp = int(value)
        elif key == "v1":
            signatures.append(value)
    return (timestamp, signatures) if timestamp is not None and signatures else None


# TYPE IN CLASS: def stripe_matches(secret, raw_body, header, now, tolerance) goes here.
