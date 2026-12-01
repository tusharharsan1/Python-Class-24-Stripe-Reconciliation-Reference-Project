"""create payment

Revision ID: 0001
Revises:
"""
import sqlalchemy as sa
from alembic import op

revision = "0001"
down_revision = None


def upgrade() -> None:
    op.create_table(
        "payment",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.String(64), nullable=False),
        sa.Column("idempotency_key", sa.String(100), nullable=False),
        sa.Column("order_ref", sa.String(64), nullable=False),
        sa.Column("amount", sa.BigInteger(), nullable=False),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("description", sa.String(255)),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("gateway_reference", sa.String(100)),
        sa.Column("payment_url", sa.String(500)),
        sa.Column("failure_reason", sa.String(500)),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_id", "idempotency_key", name="uk_payment_user_key"),
    )
    op.create_index("ix_payment_order_ref", "payment", ["order_ref"])
    op.create_index("ix_payment_gateway_reference", "payment", ["gateway_reference"])


def downgrade() -> None:
    op.drop_table("payment")
