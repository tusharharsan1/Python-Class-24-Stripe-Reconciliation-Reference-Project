# payment-service (ShopNest): the project at the END of the class "Stripe, Two Gateways and Reconciliation" (Python)

The ShopNest payment service, in FastAPI, now with **two gateways, Razorpay and Stripe**. A logged-in customer asks for a payment and says which gateway (Razorpay if nothing is said). The service saves it, asks the gateway for a payment link, and gives the link back. Then **three doors** keep the table true: the sync door, a job that asks every few minutes, and the webhook door. All three end in one function, `sync`, that **asks the gateway** and moves the payment only along the allowed arrows. Refunds give money back with the same rules. Python 3.14 (3.11 or newer), FastAPI 0.148, SQLAlchemy 2.1 (async), Alembic, MySQL 8, port **8002**.

## Where things are

| Folder | What is in it |
|---|---|
| `app/core/` | settings (read from the terminal, never keys in a file), errors, the error handler, the login check |
| `app/db/` | the tables: `payment`, `refund`, `webhook_event`, and the allowed moves of a payment |
| `app/gateways/` | our gateway words and the shape every gateway follows (`base.py`), the registry, `razorpay.py`, `stripe.py`, and the webhook signature checks (`signatures.py`) |
| `app/repositories/` | the database questions, one file for each table |
| `app/routers/` | the doors: `payments.py` (create, read, sync, refunds) and `webhooks.py` (called by the gateways, no login token) |
| `app/schemas/` | what a caller sends and what we send back |
| `app/services/` | `payment_service.py` (create, `sync`, `handle_event`), `refund_service.py`, and `reconciliation_job.py` (the job) |
| `migrations/` | `0001` the payment table (last class), `0002` the new columns and tables of this class |
| `tests/` | 167 tests |
| `tools/` | `send_webhook.py` (plays a gateway and signs the call), and two pretend gateways used by the tests |
| `given/` | what the class uses: `starter/` (copied before class), `new/` (the 5 new files, pasted whole in class), `pieces/` (the fallback: every changed file whole, as it is at the end of its part), `typed/` (the answers of the bigger typed boxes), `flawed/` (a webhook door full of bugs, for the homework) |

## The doors

| Door | What it does |
|---|---|
| `POST /api/v1/payments` | Header `Idempotency-Key`. Body `order_ref`, `amount` (smallest unit: paise or cents, at least 100), optional `description`, `gateway` (`RAZORPAY` or `STRIPE`) and `currency` (`INR` if left out). **201** new, **200** the same key again, **409** the same key with something else changed, **400** an unknown gateway. |
| `POST /api/v1/payments/{id}/sync` | Ask the gateway now, and follow its answer. |
| `POST /api/v1/payments/{id}/refunds`, `GET .../refunds` | Give money back, with its own `Idempotency-Key`. **409** if the payment is not paid or not enough is left. |
| `POST /webhooks/razorpay`, `POST /webhooks/stripe` | Called by the gateway. **400** bad signature, **200** handled, ignored or seen before, **5xx** if we fail, so the gateway calls again. |

## Run it

```bash
python3 -m venv .venv && source .venv/bin/activate && pip install -r requirements-dev.txt
cp .env.example .env            # then put your MySQL password in it
alembic upgrade head
```

Put the keys in the terminal, never in a file: `RAZORPAY_KEY_ID`, `RAZORPAY_KEY_SECRET`, `STRIPE_SECRET_KEY` (test keys only: `rzp_test_...`, `sk_test_...`), `RAZORPAY_WEBHOOK_SECRET`, and `STRIPE_WEBHOOK_SECRET` from `stripe listen --print-secret`. Then:

```bash
RECONCILE_INTERVAL_SECONDS=20 RECONCILE_MIN_AGE_MINUTES=0 uvicorn app.main:app --port 8002 --reload
```

The user service (port 8001) must run, because it gives the login tokens. For webhooks from Stripe on a laptop, run the Stripe CLI: `stripe listen --events checkout.session.completed,checkout.session.expired --forward-to localhost:8002/webhooks/stripe`.

## Tests

`pytest -q` runs 167 tests on a test database (its name ends in `_test`, made by our own migrations). They check both signature checks, both gateways (with the gateway calls played by `respx`), the registry, `sync` and `apply`, the job, two writers on one real row, the webhook door, and refunds.

## Tested against the real Stripe (test mode, 1 December 2026)

Through this service and the Stripe CLI: a real Checkout Session in dollars (its address was 407 letters long); a signed call that said "completed" before the card was `Ignored`; a changed body and an hour-old call were `Bad signature`; after a test card payment the real webhook made the payment PAID with a real `pi_...` id, and the same event again was `Seen before`; a refund of 1000 was `201`, the same key `200`, and too much `409`; with the listener stopped, the job found a second paid payment by itself.
