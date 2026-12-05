"""Add agent_tool_config and agent_source_config tables.

Revision ID: a2b4c6d8e0f1
Revises: f8b2d4e6a1c3
Create Date: 2026-12-05 17:26:00.000000
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "a2b4c6d8e0f1"
down_revision: Union[str, Sequence[str], None] = "f8b2d4e6a1c3"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "agent_source_config",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("source_key", sa.String(length=80), nullable=False),
        sa.Column(
            "is_enabled", sa.Boolean(), server_default=sa.text("true"), nullable=False
        ),
        sa.Column("updated_by_id", sa.Integer(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["updated_by_id"],
            ["app_user.id"],
            name=op.f("fk_agent_source_config_updated_by_id_app_user"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_agent_source_config")),
        sa.UniqueConstraint("source_key", name=op.f("uq_agent_source_config_source_key")),
    )
    op.create_index(
        op.f("ix_agent_source_config_updated_by_id"),
        "agent_source_config",
        ["updated_by_id"],
        unique=False,
    )

    op.create_table(
        "agent_tool_config",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("tool_name", sa.String(length=80), nullable=False),
        sa.Column(
            "is_enabled", sa.Boolean(), server_default=sa.text("true"), nullable=False
        ),
        sa.Column(
            "allowed_actors", postgresql.JSONB(astext_type=sa.Text()), nullable=False
        ),
        sa.Column("updated_by_id", sa.Integer(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["updated_by_id"],
            ["app_user.id"],
            name=op.f("fk_agent_tool_config_updated_by_id_app_user"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_agent_tool_config")),
        sa.UniqueConstraint("tool_name", name=op.f("uq_agent_tool_config_tool_name")),
    )
    op.create_index(
        op.f("ix_agent_tool_config_updated_by_id"),
        "agent_tool_config",
        ["updated_by_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(
        op.f("ix_agent_tool_config_updated_by_id"), table_name="agent_tool_config"
    )
    op.drop_table("agent_tool_config")
    op.drop_index(
        op.f("ix_agent_source_config_updated_by_id"), table_name="agent_source_config"
    )
    op.drop_table("agent_source_config")
