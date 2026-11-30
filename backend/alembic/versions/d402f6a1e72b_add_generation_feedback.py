"""Add private generation feedback and allow unlinked learning candidates."""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "d402f6a1e72b"
down_revision: str | Sequence[str] | None = "c57e94680fa1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.alter_column("knowledgefact", "entity_id", existing_type=sa.Integer(), nullable=True)
    op.create_table(
        "generationfeedback",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("generation_id", sa.String(36), nullable=False, unique=True),
        sa.Column("owner_id", sa.Integer(), sa.ForeignKey("user.id", ondelete="CASCADE"), nullable=False),
        sa.Column("project_id", sa.Integer(), sa.ForeignKey("project.id", ondelete="CASCADE"), nullable=True),
        sa.Column("candidate_id", sa.Integer(), sa.ForeignKey("knowledgefact.id", ondelete="SET NULL"), unique=True),
        sa.Column("outcome", sa.String(), nullable=False),
        sa.Column("category", sa.String(), nullable=True),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("diff", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_generationfeedback_id", "generationfeedback", ["id"])
    op.create_index("ix_generationfeedback_owner_id", "generationfeedback", ["owner_id"])


def downgrade() -> None:
    connection = op.get_bind()
    if connection.execute(sa.text("SELECT COUNT(*) FROM knowledgefact WHERE entity_id IS NULL")).scalar_one():
        raise RuntimeError("Delete or migrate unlinked feedback candidates before downgrading")
    op.drop_table("generationfeedback")
    op.alter_column("knowledgefact", "entity_id", existing_type=sa.Integer(), nullable=False)
