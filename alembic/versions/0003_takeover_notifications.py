"""takeover audit fields on conversations + staff_notifications

Revision ID: 0003_takeover_notify
Revises: 0002_embeddings
Create Date: 2026-12-02
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0003_takeover_notify"
down_revision: str | None = "0002_embeddings"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

JSON_TYPE = sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")


def upgrade() -> None:
    with op.batch_alter_table("conversations", schema=None) as batch_op:
        batch_op.add_column(sa.Column("taken_over_at", sa.DateTime(timezone=True), nullable=True))
        batch_op.add_column(sa.Column("taken_over_by", sa.Uuid(), nullable=True))
        batch_op.add_column(sa.Column("released_at", sa.DateTime(timezone=True), nullable=True))
        batch_op.create_foreign_key(
            "fk_conversations_taken_over_by_staff_users", "staff_users", ["taken_over_by"], ["id"],
            ondelete="SET NULL",
        )

    op.create_table(
        "staff_notifications",
        sa.Column("conversation_id", sa.Uuid(), nullable=True),
        sa.Column("customer_id", sa.Uuid(), nullable=True),
        sa.Column("type", sa.String(length=50), nullable=False),
        sa.Column("payload", JSON_TYPE, nullable=False),
        sa.Column("read_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("read_by", sa.Uuid(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("(CURRENT_TIMESTAMP)"),
                  nullable=False),
        sa.ForeignKeyConstraint(["conversation_id"], ["conversations.id"],
                                name="fk_staff_notifications_conversation_id_conversations", ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["customer_id"], ["customers.id"],
                                name="fk_staff_notifications_customer_id_customers", ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["read_by"], ["staff_users.id"],
                                name="fk_staff_notifications_read_by_staff_users", ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id", name="pk_staff_notifications"),
    )
    with op.batch_alter_table("staff_notifications", schema=None) as batch_op:
        batch_op.create_index("ix_staff_notifications_conversation_id", ["conversation_id"], unique=False)
        batch_op.create_index("ix_staff_notifications_created_at", ["created_at"], unique=False)
        batch_op.create_index("ix_staff_notifications_read_at", ["read_at"], unique=False)
        batch_op.create_index("ix_staff_notifications_type", ["type"], unique=False)
        batch_op.create_index(
            "uq_staff_notifications_unread", ["conversation_id", "type"], unique=True,
            postgresql_where=sa.text("read_at IS NULL"), sqlite_where=sa.text("read_at IS NULL"),
        )


def downgrade() -> None:
    with op.batch_alter_table("staff_notifications", schema=None) as batch_op:
        batch_op.drop_index("uq_staff_notifications_unread",
                            postgresql_where=sa.text("read_at IS NULL"), sqlite_where=sa.text("read_at IS NULL"))
        batch_op.drop_index("ix_staff_notifications_type")
        batch_op.drop_index("ix_staff_notifications_read_at")
        batch_op.drop_index("ix_staff_notifications_created_at")
        batch_op.drop_index("ix_staff_notifications_conversation_id")
    op.drop_table("staff_notifications")
    with op.batch_alter_table("conversations", schema=None) as batch_op:
        batch_op.drop_constraint("fk_conversations_taken_over_by_staff_users", type_="foreignkey")
        batch_op.drop_column("released_at")
        batch_op.drop_column("taken_over_by")
        batch_op.drop_column("taken_over_at")
