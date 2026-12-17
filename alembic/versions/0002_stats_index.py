"""Покрывающий частичный индекс под запрос статистики по категориям.

Revision ID: 0002
Revises: 0001
"""
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Запрос читает только created_at, category, urgency и только строки done.
    # Частичный (WHERE status='done') + INCLUDE -> index-only scan, в таблицу ходить не нужно.
    op.execute(
        "CREATE INDEX ix_tickets_done_created_cov ON tickets (created_at) "
        "INCLUDE (category, urgency) WHERE status = 'done'"
    )


def downgrade() -> None:
    op.execute("DROP INDEX ix_tickets_done_created_cov")
