"""Store grounding sources with temporary visitor replies.

Revision ID: c2e4a6b8d0f1
Revises: b7d9f1a3c5e8
Create Date: 2026-12-13
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "c2e4a6b8d0f1"
down_revision: Union[str, None] = "b7d9f1a3c5e8"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("visitor_message", sa.Column("sources", sa.JSON(), nullable=True))


def downgrade() -> None:
    op.drop_column("visitor_message", "sources")
