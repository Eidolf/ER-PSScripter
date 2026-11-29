"""Add private, typed knowledge facts without changing legacy entities."""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "b12a507c91de"
down_revision: str | Sequence[str] | None = "7c89a01e23f4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "knowledgefact",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("entity_id", sa.Integer(), sa.ForeignKey("knowledgeentity.id", ondelete="CASCADE"), nullable=False),
        sa.Column("owner_id", sa.Integer(), sa.ForeignKey("user.id", ondelete="CASCADE"), nullable=False),
        sa.Column("project_id", sa.Integer(), sa.ForeignKey("project.id", ondelete="CASCADE"), nullable=True),
        sa.Column("parameter_name", sa.String(), nullable=True),
        sa.Column("meaning", sa.Text(), nullable=False),
        sa.Column("value_type", sa.String(), nullable=False),
        sa.Column("cardinality", sa.String(), nullable=False),
        sa.Column("product", sa.String(), nullable=True),
        sa.Column("product_version", sa.String(), nullable=True),
        sa.Column("module_name", sa.String(), nullable=True),
        sa.Column("evidence", sa.JSON(), nullable=False),
        sa.Column("review_status", sa.String(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
    )
    for column in ("id", "entity_id", "owner_id", "project_id", "product"):
        op.create_index(f"ix_knowledgefact_{column}", "knowledgefact", [column])


def downgrade() -> None:
    op.drop_table("knowledgefact")
