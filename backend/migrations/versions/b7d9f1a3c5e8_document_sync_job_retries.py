"""SA-50: automatic retries of failed document sync jobs.

Adds document_sync_job.next_retry_at: when Celery beat puts a job that failed
for a temporary reason back to pending. Only a failed job can have one.

Revision ID: b7d9f1a3c5e8
Revises: f3a7c2e9d1b4
Create Date: 2026-12-09 12:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'b7d9f1a3c5e8'
down_revision: Union[str, Sequence[str], None] = 'f3a7c2e9d1b4'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column(
        'document_sync_job',
        sa.Column('next_retry_at', sa.DateTime(timezone=True), nullable=True),
    )
    op.create_check_constraint(
        op.f('ck_document_sync_job_retry_only_when_failed'),
        'document_sync_job',
        "next_retry_at IS NULL OR status = 'failed'",
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_constraint(
        op.f('ck_document_sync_job_retry_only_when_failed'), 'document_sync_job', type_='check'
    )
    op.drop_column('document_sync_job', 'next_retry_at')
