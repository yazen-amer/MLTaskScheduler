"""Initial durable job table. Schema is frozen here rather than imported from models."""

import sqlalchemy as sa
from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "jobs",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "kind",
            sa.Enum(
                "inference",
                "training",
                name="workloadkind",
                native_enum=False,
                create_constraint=True,
            ),
            nullable=False,
        ),
        sa.Column(
            "status",
            sa.Enum(
                "queued",
                "running",
                "succeeded",
                "failed",
                "cancelled",
                name="jobstatus",
                native_enum=False,
                create_constraint=True,
            ),
            nullable=False,
        ),
        sa.Column("parameters", sa.JSON(), nullable=False),
        sa.Column("cpu", sa.Integer(), nullable=False),
        sa.Column("memory_mb", sa.Integer(), nullable=False),
        sa.Column("gpu", sa.Integer(), nullable=False),
        sa.Column("priority", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("error", sa.String(2048), nullable=True),
        sa.CheckConstraint("cpu >= 1 AND memory_mb >= 64 AND gpu >= 0", name="valid_resources"),
        sa.CheckConstraint("priority >= 0 AND priority <= 100", name="valid_priority"),
        sa.CheckConstraint("version >= 1", name="valid_version"),
    )
    op.create_index("ix_jobs_queue", "jobs", ["status", "created_at", "id"])


def downgrade():
    op.drop_table("jobs")
