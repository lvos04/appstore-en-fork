"""forkregister (B08-005): fork_repo en fork_measurement

Alleen nieuwe tabellen; er wordt niets aan bestaande gegevens veranderd. Terug (downgrade) verwijdert alleen deze twee
tabellen (het register en de metingen); er wordt nooit iets naar een upstream- of fork-repo geschreven.

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-08
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "fork_repo",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("key", sa.String(length=40), nullable=False),
        sa.Column("name", sa.String(length=80), nullable=False),
        sa.Column("fork_repo", sa.Text(), nullable=False),
        sa.Column("baseline_path", sa.String(length=255), nullable=False),
        sa.Column("baseline_section", sa.String(length=80), nullable=True),
        sa.Column("fork_ref", sa.String(length=200), nullable=False),
        sa.Column("upstream_repo", sa.Text(), nullable=True),
        sa.Column("tracked_ref", sa.String(length=200), nullable=False),
        sa.Column("pinned_upstream_commit", sa.String(length=40), nullable=True),
        sa.Column("own_commit", sa.String(length=40), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("last_measured_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_ok_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error_code", sa.String(length=64), nullable=True),
        sa.Column("requested_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("not_before", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("row_version", sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_fork_repo")),
        sa.UniqueConstraint("key", name=op.f("uq_fork_repo_key")),
    )
    op.create_table(
        "fork_measurement",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("fork_id", sa.Uuid(), nullable=False),
        sa.Column("measured_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("outcome", sa.String(length=32), nullable=False),
        sa.Column("error_code", sa.String(length=64), nullable=True),
        sa.Column("upstream_commit", sa.String(length=40), nullable=True),
        sa.Column("pinned_upstream_commit", sa.String(length=40), nullable=True),
        sa.Column("fork_commit", sa.String(length=40), nullable=True),
        sa.Column("commits_behind", sa.Integer(), nullable=True),
        sa.Column("commits_ahead", sa.Integer(), nullable=True),
        sa.Column("trace_id", sa.String(length=36), nullable=False),
        sa.ForeignKeyConstraint(
            ["fork_id"],
            ["fork_repo.id"],
            name=op.f("fk_fork_measurement_fork_id_fork_repo"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_fork_measurement")),
    )
    op.create_index(op.f("ix_fork_measurement_fork_id"), "fork_measurement", ["fork_id"], unique=False)


def downgrade() -> None:
    op.drop_index(op.f("ix_fork_measurement_fork_id"), table_name="fork_measurement")
    op.drop_table("fork_measurement")
    op.drop_table("fork_repo")
