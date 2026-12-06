"""Add the cosine HNSW index for document passages.

Revision ID: f3a7c2e9d1b4
Revises: 69d9d8a8ff18
Create Date: 2026-12-06
"""

from typing import Sequence, Union

from alembic import op


revision: str = "f3a7c2e9d1b4"
down_revision: Union[str, Sequence[str], None] = "69d9d8a8ff18"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_index(
        "ix_document_passage_embedding_hnsw",
        "document_passage",
        ["embedding"],
        postgresql_using="hnsw",
        postgresql_ops={"embedding": "vector_cosine_ops"},
        postgresql_with={"m": 16, "ef_construction": 64},
    )


def downgrade() -> None:
    op.drop_index("ix_document_passage_embedding_hnsw", table_name="document_passage")
