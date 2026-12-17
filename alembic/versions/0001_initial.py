"""tickets + categories (без индексов под статистику: это baseline для замеров)

Revision ID: 0001
Revises:
"""
import sqlalchemy as sa
from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    categories = op.create_table(
        "categories",
        sa.Column("slug", sa.String(32), primary_key=True),
        sa.Column("title", sa.String(64), nullable=False),
    )
    op.bulk_insert(categories, [
        {"slug": "payment", "title": "Оплата"},
        {"slug": "delivery", "title": "Доставка"},
        {"slug": "refund", "title": "Возврат"},
        {"slug": "technical", "title": "Техническая проблема"},
        {"slug": "other", "title": "Другое"},
    ])
    op.create_table(
        "tickets",
        sa.Column("id", sa.BigInteger, primary_key=True, autoincrement=True),
        sa.Column("external_id", sa.String(128), nullable=False, unique=True),
        sa.Column("text", sa.Text, nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default="pending"),
        sa.Column("category", sa.String(32)),
        sa.Column("urgency", sa.String(16)),
        sa.Column("summary", sa.Text),
        sa.Column("order_id", sa.String(64)),
        sa.Column("needs_human", sa.Boolean),
        sa.Column("draft_reply", sa.Text),
        sa.Column("error", sa.Text),
        sa.Column("attempts", sa.Integer, nullable=False, server_default="0"),
        sa.Column("claimed_at", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("processed_at", sa.DateTime(timezone=True)),
    )


def downgrade() -> None:
    op.drop_table("tickets")
    op.drop_table("categories")
