"""Add agent_pending_action table for explicit human confirmation of mutating tool calls.

Revision ID: f8b2d4e6a1c3
Revises: e7a1c3d5f9b2
Create Date: 2026-12-05 17:05:00.000000
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "f8b2d4e6a1c3"
down_revision: Union[str, Sequence[str], None] = "0df6a1bdda01"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "agent_pending_action",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("conversation_id", sa.Integer(), nullable=True),
        sa.Column("tool_name", sa.String(length=80), nullable=False),
        sa.Column(
            "arguments_json", postgresql.JSONB(astext_type=sa.Text()), nullable=False
        ),
        sa.Column("summary", sa.Text(), nullable=False),
        sa.Column(
            "status", sa.String(length=20), server_default="pending", nullable=False
        ),
        sa.Column(
            "result_json", postgresql.JSONB(astext_type=sa.Text()), nullable=True
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'confirmed', 'cancelled', 'expired')",
            name=op.f("ck_agent_pending_action_status_allowed"),
        ),
        sa.ForeignKeyConstraint(
            ["conversation_id"],
            ["conversation.id"],
            name=op.f("fk_agent_pending_action_conversation_id_conversation"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["app_user.id"],
            name=op.f("fk_agent_pending_action_user_id_app_user"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_agent_pending_action")),
    )
    op.create_index(
        op.f("ix_agent_pending_action_conversation_id"),
        "agent_pending_action",
        ["conversation_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_agent_pending_action_expires_at"),
        "agent_pending_action",
        ["expires_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_agent_pending_action_user_id"),
        "agent_pending_action",
        ["user_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(
        op.f("ix_agent_pending_action_user_id"), table_name="agent_pending_action"
    )
    op.drop_index(
        op.f("ix_agent_pending_action_expires_at"), table_name="agent_pending_action"
    )
    op.drop_index(
        op.f("ix_agent_pending_action_conversation_id"),
        table_name="agent_pending_action",
    )
    op.drop_table("agent_pending_action")
