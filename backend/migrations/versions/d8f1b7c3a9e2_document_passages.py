"""SA-46: store document chunks and their vector embeddings.

Revision ID: d8f1b7c3a9e2
Revises: c9e1a3b5d7f2
Create Date: 2026-12-05
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from pgvector.sqlalchemy import Vector


revision: str = "d8f1b7c3a9e2"
down_revision: Union[str, Sequence[str], None] = "c9e1a3b5d7f2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    op.create_table(
        "document_passage",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("version_id", sa.Integer(), nullable=False),
        sa.Column("chunk_index", sa.Integer(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("page_number", sa.SmallInteger(), nullable=True),
        sa.Column("section", sa.Text(), nullable=True),
        sa.Column("content_sha256", sa.String(length=64), nullable=False),
        sa.Column("embedding", Vector(1024), nullable=False),
        sa.Column("embedding_model", sa.String(length=120), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("chunk_index >= 0", name=op.f("ck_document_passage_chunk_index_nonnegative")),
        sa.CheckConstraint("length(content_sha256) = 64", name=op.f("ck_document_passage_content_sha256_length")),
        sa.CheckConstraint("length(text) > 0", name=op.f("ck_document_passage_text_nonempty")),
        sa.ForeignKeyConstraint(
            ["version_id"],
            ["document_version.id"],
            name=op.f("fk_document_passage_version_id_document_version"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_document_passage")),
        sa.UniqueConstraint(
            "version_id", "chunk_index", name="uq_document_passage_version_chunk_index"
        ),
    )


def downgrade() -> None:
    op.drop_table("document_passage")
