# Today's starter: copy it over your Class 23 project before class

These files are plumbing, with no new idea in them: the settings, the errors, the new columns and tables (one
migration), the request and answer models, the repositories, the words that every gateway answers in, and the
pretend gateways. Copy the folder's content into your project folder, over the old files, then run
`alembic upgrade head`. Your Class 23 service keeps working, and your PENDING payments stay in the table.

- `app/core/config.py`
- `app/core/errors.py`
- `app/core/handlers.py`
- `app/db/models.py`
- `migrations/versions/0002_two_gateways_webhooks_refunds.py`
- `app/schemas/payment.py`
- `app/repositories/payment_repository.py`
- `app/repositories/refund_repository.py`
- `app/repositories/webhook_event_repository.py`
- `app/webhooks/__init__.py`
- `tools/fake_stripe.py`
- `tools/fake_razorpay.py`
- `tools/send_webhook.py`
- `app/gateways/base.py`
