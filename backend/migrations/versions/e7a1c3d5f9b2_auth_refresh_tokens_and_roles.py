"""Add auth_refresh_token table and seed canonical roles (candidat, responsable).

Revision ID: e7a1c3d5f9b2
Revises: d6f8a0b2c4e6
Create Date: 2026-12-02 19:35:00.000000
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "e7a1c3d5f9b2"
down_revision: Union[str, Sequence[str], None] = "a17c3d8e4b61"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "auth_refresh_token",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["app_user.id"],
            name=op.f("fk_auth_refresh_token_user_id_app_user"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_auth_refresh_token")),
        sa.UniqueConstraint("token_hash", name=op.f("uq_auth_refresh_token_token_hash")),
    )
    op.create_index(
        op.f("ix_auth_refresh_token_expires_at"),
        "auth_refresh_token",
        ["expires_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_auth_refresh_token_user_id"),
        "auth_refresh_token",
        ["user_id"],
        unique=False,
    )

    op.execute(
        """
        INSERT INTO role (code, name)
        VALUES
            ('candidat', 'Candidat'),
            ('responsable', 'Responsable')
        ON CONFLICT (code) DO NOTHING;
        """
    )


def downgrade() -> None:
    op.execute(
        """
        DELETE FROM role r
        WHERE r.code IN ('candidat', 'responsable')
          AND NOT EXISTS (SELECT 1 FROM app_user u WHERE u.role_id = r.id);
        """
    )
    op.drop_index(op.f("ix_auth_refresh_token_user_id"), table_name="auth_refresh_token")
    op.drop_index(op.f("ix_auth_refresh_token_expires_at"), table_name="auth_refresh_token")
    op.drop_table("auth_refresh_token")
