"""two gateways, webhook events and refunds

Revision ID: 0002
Revises: 0001
"""
import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"


def upgrade() -> None:
    # Ask the gateway: its id of the payment (pay_... or pi_...), needed later to give money back, and a version counter.
    # The version goes up by one on every update, so two updates cannot overwrite each other.
    op.add_column("payment", sa.Column("gateway_payment_id", sa.String(100)))
    op.add_column("payment", sa.Column("version", sa.BigInteger(), nullable=False, server_default="0"))

    # Two gateways: which gateway has this payment. Every payment made before this column existed went to Razorpay.
    op.add_column("payment", sa.Column("gateway", sa.String(20), nullable=False, server_default="RAZORPAY"))
    op.create_index("ix_payment_gateway_reference_pair", "payment", ["gateway", "gateway_reference"])
    # A real Stripe address is about 400 letters long (a Razorpay one is about 30). 500 is too near, so we give it room.
    op.alter_column("payment", "payment_url", type_=sa.String(2000), existing_type=sa.String(500))

    # The webhook door: one row for every event we handled. The gateway and the event id are the key.
    op.create_table(
        "webhook_event",
        sa.Column("gateway", sa.String(20), nullable=False),
        sa.Column("event_id", sa.String(100), nullable=False),
        sa.Column("event_name", sa.String(60), nullable=False),
        sa.Column("payload", sa.Text(), nullable=False),
        sa.Column("received_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("gateway", "event_id"),
    )

    # Giving money back: one row for every refund we ask for, and how much of the payment is already given back.
    op.create_table(
        "refund",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("payment_id", sa.Uuid(), nullable=False),
        sa.Column("idempotency_key", sa.String(100), nullable=False),
        sa.Column("amount", sa.BigInteger(), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("gateway_refund_id", sa.String(100)),
        sa.Column("failure_reason", sa.String(500)),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("payment_id", "idempotency_key", name="uk_refund_payment_key"),  # one key, one refund
        sa.ForeignKeyConstraint(["payment_id"], ["payment.id"], name="fk_refund_payment"),
    )
    op.add_column("payment", sa.Column("refunded_amount", sa.BigInteger(), nullable=False, server_default="0"))


def downgrade() -> None:
    op.drop_column("payment", "refunded_amount")
    op.drop_table("refund")
    op.drop_table("webhook_event")
    op.alter_column("payment", "payment_url", type_=sa.String(500), existing_type=sa.String(2000))
    op.drop_index("ix_payment_gateway_reference_pair", table_name="payment")
    op.drop_column("payment", "gateway")
    op.drop_column("payment", "version")
    op.drop_column("payment", "gateway_payment_id")
