def stripe_matches(secret: str, raw_body: bytes, header: str | None, now: int, tolerance: int) -> bool:
    parsed = parse_stripe_header(header) if secret else None
    if parsed is None:
        return False
    timestamp, signatures = parsed
    if abs(now - timestamp) > tolerance:
        return False  # too old, or from the future: it may be a copy that somebody sends again
    expected = hmac_hex(secret, f"{timestamp}.".encode() + raw_body)
    return any(hmac.compare_digest(expected, signature) for signature in signatures)
