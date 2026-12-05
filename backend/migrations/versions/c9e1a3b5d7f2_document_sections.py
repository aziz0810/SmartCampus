"""SA-44: extracted text sections of document versions.

Adds document_section: the text of a document_version in reading order
(page or heading, text). Passages for search (SA-45/46) are cut from it.
Existing tables are not modified.

Revision ID: c9e1a3b5d7f2
Revises: a2b4c6d8e0f1
Create Date: 2026-12-05 18:17:12.050166

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'c9e1a3b5d7f2'
down_revision: Union[str, Sequence[str], None] = 'a2b4c6d8e0f1'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table('document_section',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('version_id', sa.Integer(), nullable=False),
    sa.Column('position', sa.SmallInteger(), nullable=False),
    sa.Column('page_number', sa.SmallInteger(), nullable=True),
    sa.Column('heading', sa.Text(), nullable=True),
    sa.Column('heading_level', sa.SmallInteger(), nullable=True),
    sa.Column('text', sa.Text(), nullable=False),
    sa.CheckConstraint('(heading IS NULL) = (heading_level IS NULL)', name=op.f('ck_document_section_heading_has_level')),
    sa.CheckConstraint('heading_level IS NULL OR (heading_level BETWEEN 1 AND 9)', name=op.f('ck_document_section_heading_level_range')),
    sa.CheckConstraint('page_number IS NULL OR page_number > 0', name=op.f('ck_document_section_page_number_positive')),
    sa.CheckConstraint('position > 0', name=op.f('ck_document_section_position_positive')),
    sa.ForeignKeyConstraint(['version_id'], ['document_version.id'], name=op.f('fk_document_section_version_id_document_version'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_document_section')),
    sa.UniqueConstraint('version_id', 'position', name='uq_document_section_version_position')
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_table('document_section')
