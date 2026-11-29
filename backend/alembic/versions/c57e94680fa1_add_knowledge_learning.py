"""Add traceable private learning metadata to knowledge facts."""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "c57e94680fa1"
down_revision: str | Sequence[str] | None = "b12a507c91de"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("knowledgefact", sa.Column("kind", sa.String(), nullable=False, server_default="fact"))
    op.add_column("knowledgefact", sa.Column("prior_decision", sa.Text(), nullable=True))
    op.add_column("knowledgefact", sa.Column("test_reference", sa.String(), nullable=True))
    op.add_column("knowledgefact", sa.Column("snippet_version_id", sa.Integer(), nullable=True))
    op.add_column("knowledgefact", sa.Column("review_note", sa.Text(), nullable=True))
    op.add_column("knowledgefact", sa.Column("reviewed_at", sa.DateTime(), nullable=True))
    op.create_foreign_key(
        "fk_knowledgefact_snippet_version",
        "knowledgefact",
        "snippetversion",
        ["snippet_version_id"],
        ["id"],
        ondelete="SET NULL",
    )


def downgrade() -> None:
    op.drop_constraint("fk_knowledgefact_snippet_version", "knowledgefact", type_="foreignkey")
    for column in ("reviewed_at", "review_note", "snippet_version_id", "test_reference", "prior_decision", "kind"):
        op.drop_column("knowledgefact", column)
