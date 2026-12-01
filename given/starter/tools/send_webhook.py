"""Pretends to be a gateway: makes a webhook body, signs it the way the gateway does, and sends it to our service.

    python3 tools/send_webhook.py stripe evt_1 checkout.session.completed cs_test_...
    python3 tools/send_webhook.py stripe evt_2 checkout.session.completed cs_test_... --tamper     (changed after signing)
    python3 tools/send_webhook.py stripe evt_3 checkout.session.completed cs_test_... --age 3600   (one hour old)
    python3 tools/send_webhook.py razorpay evt_4 payment_link.paid plink_...

The secret is read from STRIPE_WEBHOOK_SECRET or RAZORPAY_WEBHOOK_SECRET. The body has only what our service reads:
a real body is much longer."""
import argparse
import hashlib
import hmac
import json
import os
import time
import urllib.error
import urllib.request

parser = argparse.ArgumentParser()
parser.add_argument("gateway", choices=["stripe", "razorpay"])
parser.add_argument("event_id")
parser.add_argument("event_type")
parser.add_argument("reference", help="the cs_test_... session or the plink_... link")
parser.add_argument("--age", type=int, default=0, help="how many seconds old the call claims to be")
parser.add_argument("--tamper", action="store_true", help="change one letter of the body AFTER signing")
parser.add_argument("--service", default="http://localhost:8002", help="where our payment service runs")
args = parser.parse_args()

if args.gateway == "stripe":
    body = json.dumps({"id": args.event_id, "object": "event", "type": args.event_type,
                       "data": {"object": {"id": args.reference, "object": "checkout.session"}}}).encode()
    secret = os.environ["STRIPE_WEBHOOK_SECRET"]
    t = int(time.time()) - args.age
    signature = hmac.new(secret.encode(), f"{t}.".encode() + body, hashlib.sha256).hexdigest()  # Stripe signs "time.body"
    headers = {"Stripe-Signature": f"t={t},v1={signature}"}
else:
    body = json.dumps({"event": args.event_type, "payload": {"payment_link": {"entity": {"id": args.reference}}}}).encode()
    secret = os.environ["RAZORPAY_WEBHOOK_SECRET"]
    signature = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()  # Razorpay signs only the body
    headers = {"X-Razorpay-Signature": signature, "x-razorpay-event-id": args.event_id}

if args.tamper:
    body = body.replace(b"completed", b"completer").replace(b"paid", b"paie")  # a man in the middle

request = urllib.request.Request(f"{args.service}/webhooks/{args.gateway}", data=body, method="POST",
                                 headers={"Content-Type": "application/json", **headers})
try:
    with urllib.request.urlopen(request) as response:
        print(response.read().decode(), f"\nHTTP {response.status}")
except urllib.error.HTTPError as error:
    print(error.read().decode(), f"\nHTTP {error.code}")
