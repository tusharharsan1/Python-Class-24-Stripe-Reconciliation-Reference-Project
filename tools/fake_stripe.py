#!/usr/bin/env python3
"""A pretend Stripe for class and tests. It is NOT Stripe. Its fields, ids and rules were copied from Stripe's own
API pages (docs.stripe.com, checked 19 Nov 2026). Real Stripe is not needed to do the class.

Run:    python3 tools/fake_stripe.py 8098
Use:    STRIPE_BASE_URL=http://localhost:8098 STRIPE_SECRET_KEY=sk_test_pretend

It checks the same rules that the real pages list: the login (the secret key, with an empty password), mode=payment,
a success_url, an amount of at least 50 (the minimum charge), expires_at between 30 minutes and 24 hours ahead,
and the Idempotency-Key header: the same key with the SAME FORM (every field, also expires_at) gives the same session,
and the same key with another form is refused. (Checked against a real Stripe sandbox on 19 Nov 2026: the real limit
has about a minute of slack, 29 minutes was accepted. The pretend one is strict.)

Stripe calls the page of a payment "Checkout". A Checkout Session has two statuses that are easy to mix up:
    status          open, complete or expired
    payment_status  paid or unpaid   (complete with unpaid: a slow payment method, the money is still on its way)

Remote control (not part of Stripe):
    POST /_control?delay=8             every answer waits 8 seconds (to test the timeout)
    POST /_control?fail=500            every answer is this status (0 = normal)
    POST /_paid/<session id>           the customer paid: status complete, payment_status paid, and a payment_intent
    POST /_complete_unpaid/<session>   the customer finished, but the money is on its way: complete and unpaid
    POST /_expire/<session id>         the session expired: status expired
    GET  /_count                       how many sessions exist
Also pretends:
    GET  /v1/checkout/sessions/<id>    the session
    POST /v1/checkout/sessions/<id>/expire
    POST /v1/refunds                   form: payment_intent and amount. A bigger amount than is left is refused.
"""
import base64
import json
import random
import string
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote_plus, urlparse

SECRET_KEY = "sk_test_pretend"
sessions = {}       # cs_test_... -> session
idempotent = {}     # Idempotency-Key -> (form, answer status, answer body)
intents = {}        # pi_... -> {"amount": paid amount, "refunded": sum of refunds}
state = {"delay": 0.0, "fail": 0}


def rand(n):
    return "".join(random.choices(string.ascii_letters + string.digits, k=n))


def error(message, param=None, code=None, kind="invalid_request_error"):
    body = {"error": {"message": message, "type": kind}}
    if param:
        body["error"]["param"] = param
    if code:
        body["error"]["code"] = code
    return body


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def send(self, status, body, replayed=False):
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        if replayed:
            self.send_header("Idempotent-Replayed", "true")
        self.end_headers()
        self.wfile.write(data)

    def read_body(self):
        # An HTTP client may send the body in pieces (Transfer-Encoding: chunked). A real server reads that too.
        if "chunked" in self.headers.get("Transfer-Encoding", "").lower():
            body = b""
            while True:
                size = int(self.rfile.readline().strip() or b"0", 16)
                if size == 0:
                    self.rfile.readline()
                    return body
                body += self.rfile.read(size)
                self.rfile.readline()
        length = int(self.headers.get("Content-Length") or 0)
        return self.rfile.read(length) if length else b""

    def authorised(self):
        header = self.headers.get("Authorization", "")
        try:
            if header.startswith("Basic "):
                return base64.b64decode(header[6:]).decode() == SECRET_KEY + ":"
            if header.startswith("Bearer "):
                return header[7:] == SECRET_KEY
        except Exception:
            pass
        return False

    def form(self, raw):
        # a form body:  line_items[0][quantity]=1&mode=payment  ->  {"line_items[0][quantity]": "1", "mode": "payment"}
        return {k: v[0] for k, v in parse_qs(raw.decode(), keep_blank_values=True).items()}

    def session_answer(self, s):
        return dict(s)

    def pause_or_fail(self):
        time.sleep(state["delay"])
        if state["fail"]:
            self.send(state["fail"], error("pretend failure", kind="api_error"))
            return True
        return False

    def idempotent_call(self, form, make):
        """Runs make() once for each Idempotency-Key. The same key and form gives the saved answer."""
        key = self.headers.get("Idempotency-Key")
        if key is None:
            status, body = make()
            return self.send(status, body)
        if key in idempotent:
            old_form, status, body = idempotent[key]
            if old_form != form:
                return self.send(400, error(
                    f"Keys for idempotent requests can only be used with the same parameters they were first used with. "
                    f"Try using a key other than '{key}' if you meant to execute a different request.",
                    kind="idempotency_error"))
            return self.send(status, body, replayed=True)
        status, body = make()
        idempotent[key] = (form, status, body)
        self.send(status, body)

    def do_GET(self):
        path = urlparse(self.path).path
        if path == "/_count":
            return self.send(200, {"count": len(sessions)})
        if path.startswith("/v1/checkout/sessions/"):
            if self.pause_or_fail():
                return
            if not self.authorised():
                return self.send(401, error("Invalid API Key provided: sk_test_****", kind="invalid_request_error"))
            sid = path.rsplit("/", 1)[1]
            s = sessions.get(sid)
            return self.send(200, self.session_answer(s)) if s else self.send(404, error(
                f"No such checkout.session: '{sid}'", param="session", code="resource_missing"))
        self.send(404, error("Unrecognized request URL"))

    def create_session(self, form):
        if form.get("mode") != "payment":
            return 400, error("Invalid mode: must be one of payment, setup, or subscription", param="mode")
        if not form.get("success_url"):
            return 400, error("Missing required param: success_url.", param="success_url")
        currency = form.get("line_items[0][price_data][currency]", "")
        if len(currency) != 3 or currency != currency.lower():
            return 400, error("Invalid currency: must be a lower case ISO code, like usd", param="line_items[0][price_data][currency]")
        try:
            amount = int(form.get("line_items[0][price_data][unit_amount]", ""))
        except ValueError:
            return 400, error("Invalid integer: unit_amount", param="line_items[0][price_data][unit_amount]")
        if amount < 50:
            return 400, error(f"The Checkout Session's total amount due must add up to at least $0.50 {currency.upper()}", code="amount_too_small")
        expires = int(form.get("expires_at", int(time.time()) + 24 * 3600))
        if expires < time.time() + 30 * 60:
            return 400, error("The `expires_at` timestamp must be at least 30 minutes from Checkout Session creation.")
        if expires > time.time() + 24 * 3600:
            return 400, error("The `expires_at` timestamp must be less than 24 hours from Checkout Session creation.")
        sid = "cs_test_" + rand(58)
        s = {"id": sid, "object": "checkout.session", "amount_subtotal": amount, "amount_total": amount, "currency": currency,
             "client_reference_id": form.get("client_reference_id"), "created": int(time.time()), "expires_at": expires,
             "livemode": False, "mode": "payment", "payment_intent": None, "payment_status": "unpaid", "status": "open",
             "success_url": form["success_url"].replace("{CHECKOUT_SESSION_ID}", sid),
             "url": f"https://checkout.stripe.com/c/pay/{sid}#fidkdWxOYHwnPyd1blpxYHZxWjA0", "metadata": {}}
        sessions[sid] = s
        return 200, s

    def refund(self, form):
        pi = intents.get(form.get("payment_intent", ""))
        if pi is None:
            return 400, error(f"No such payment_intent: '{form.get('payment_intent')}'", param="payment_intent", code="resource_missing")
        amount = int(form.get("amount", pi["amount"] - pi["refunded"]))
        if amount > pi["amount"] - pi["refunded"]:
            return 400, error(f"Refund amount ({amount}) is greater than unrefunded amount on payment ({pi['amount'] - pi['refunded']}).", param="amount")
        pi["refunded"] += amount
        return 200, {"id": "re_" + rand(24), "object": "refund", "amount": amount, "currency": pi["currency"],
                     "payment_intent": form["payment_intent"], "status": "succeeded", "created": int(time.time())}

    def do_POST(self):
        parsed = urlparse(self.path)
        raw = self.read_body()
        path = parsed.path
        if path == "/_control":
            q = parse_qs(parsed.query)
            state["delay"] = float(q.get("delay", [state["delay"]])[0])
            state["fail"] = int(q.get("fail", [state["fail"]])[0])
            return self.send(200, state)
        if path.startswith("/_paid/") or path.startswith("/_complete_unpaid/") or path.startswith("/_expire/"):
            s = sessions[path.rsplit("/", 1)[1]]
            if path.startswith("/_expire/"):
                s["status"] = "expired"
            else:
                s["status"] = "complete"
                s["payment_status"] = "paid" if path.startswith("/_paid/") else "unpaid"
                s["payment_intent"] = "pi_" + rand(24)
                if s["payment_status"] == "paid":
                    intents[s["payment_intent"]] = {"amount": s["amount_total"], "refunded": 0, "currency": s["currency"]}
            return self.send(200, {"ok": True, "payment_intent": s["payment_intent"]})
        if self.pause_or_fail():
            return
        if not self.authorised():
            return self.send(401, error("Invalid API Key provided: sk_test_****"))
        form = self.form(raw)
        if path == "/v1/checkout/sessions":
            return self.idempotent_call(form, lambda: self.create_session(form))
        if path.startswith("/v1/checkout/sessions/") and path.endswith("/expire"):
            s = sessions.get(path.split("/")[4])
            if s is None:
                return self.send(404, error("No such checkout.session", code="resource_missing"))
            s["status"] = "expired"
            return self.send(200, s)
        if path == "/v1/refunds":
            return self.idempotent_call(form, lambda: self.refund(form))
        self.send(404, error("Unrecognized request URL"))


if __name__ == "__main__":
    ThreadingHTTPServer(("127.0.0.1", int(sys.argv[1]) if len(sys.argv) > 1 else 8098), Handler).serve_forever()
