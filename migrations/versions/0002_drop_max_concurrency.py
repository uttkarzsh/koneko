"""drop api_keys.max_concurrency (never enforced)

Revision ID: 0002
Revises: 0001
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0002"
down_revision: str | Sequence[str] | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("alter table api_keys drop column max_concurrency")


def downgrade() -> None:
    op.execute("alter table api_keys add column max_concurrency int not null default 4")
