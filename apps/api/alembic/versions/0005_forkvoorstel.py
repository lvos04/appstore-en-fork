"""samenvoegvoorstellen en poort (S-P5-71): fork_check en licentiekolommen op fork_repo

Alleen een nieuwe tabel en vier nullable kolommen; bestaande gegevens blijven ongemoeid. Terug (downgrade) verwijdert
alleen die tabel en kolommen.

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-08
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("fork_repo", sa.Column("license_upstream", sa.String(length=32), nullable=True))
    op.add_column("fork_repo", sa.Column("license_baseline", sa.String(length=32), nullable=True))
    op.add_column("fork_repo", sa.Column("license_missing", postgresql.JSONB(), nullable=True))
    op.add_column("fork_repo", sa.Column("license_checked_at", sa.DateTime(timezone=True), nullable=True))
    op.create_table(
        "fork_check",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("fork_id", sa.Uuid(), nullable=False),
        sa.Column("commit", sa.String(length=40), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("image_digest", sa.String(length=71), nullable=True),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("trace_id", sa.String(length=36), nullable=False),
        sa.ForeignKeyConstraint(
            ["fork_id"], ["fork_repo.id"], name=op.f("fk_fork_check_fork_id_fork_repo"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_fork_check")),
        sa.UniqueConstraint("fork_id", "commit", name="uq_fork_check_fork_commit"),
    )
    op.create_index(op.f("ix_fork_check_fork_id"), "fork_check", ["fork_id"], unique=False)


def downgrade() -> None:
    op.drop_index(op.f("ix_fork_check_fork_id"), table_name="fork_check")
    op.drop_table("fork_check")
    for col in ("license_checked_at", "license_missing", "license_baseline", "license_upstream"):
        op.drop_column("fork_repo", col)
