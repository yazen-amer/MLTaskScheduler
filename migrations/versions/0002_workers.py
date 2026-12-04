"""Worker capacity reservations and an explicit assignment lifecycle."""

import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "workers",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("name", sa.String(128), nullable=False),
        sa.Column("cpu", sa.Integer(), nullable=False),
        sa.Column("memory_mb", sa.Integer(), nullable=False),
        sa.Column("max_jobs", sa.Integer(), nullable=False),
        sa.Column("accepting", sa.Boolean(), nullable=False),
        sa.Column("reserved_cpu", sa.Integer(), nullable=False),
        sa.Column("reserved_memory_mb", sa.Integer(), nullable=False),
        sa.Column("reserved_jobs", sa.Integer(), nullable=False),
        sa.Column("reported_rss_mb", sa.Integer(), nullable=False),
        sa.Column("registered_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_report_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "cpu >= 1 AND memory_mb >= 64 AND max_jobs >= 1", name="worker_capacity"
        ),
        sa.CheckConstraint(
            "reserved_cpu >= 0 AND reserved_cpu <= cpu", name="worker_cpu_reservation"
        ),
        sa.CheckConstraint(
            "reserved_memory_mb >= 0 AND reserved_memory_mb <= memory_mb",
            name="worker_memory_reservation",
        ),
        sa.CheckConstraint(
            "reserved_jobs >= 0 AND reserved_jobs <= max_jobs", name="worker_job_slots"
        ),
    )
    with op.batch_alter_table("jobs") as batch:
        batch.drop_constraint("jobstatus", type_="check")
        batch.create_check_constraint(
            "jobstatus",
            "status IN ('queued','assigned','running','succeeded','failed','cancelled')",
        )
        batch.add_column(sa.Column("worker_id", sa.Uuid(), nullable=True))
        batch.add_column(sa.Column("assignment_token", sa.Uuid(), nullable=True))
        batch.add_column(sa.Column("assigned_at", sa.DateTime(timezone=True), nullable=True))
        batch.add_column(sa.Column("started_at", sa.DateTime(timezone=True), nullable=True))
        batch.add_column(sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True))
        batch.add_column(sa.Column("result", sa.JSON(), nullable=True))
        batch.create_foreign_key("fk_jobs_worker", "workers", ["worker_id"], ["id"])
        batch.create_index("ix_jobs_worker_status", ["worker_id", "status"])


def downgrade():
    if (
        op.get_bind()
        .execute(
            sa.text(
                "SELECT 1 FROM jobs WHERE status IN ('assigned','running') "
                "AND worker_id IS NOT NULL LIMIT 1"
            )
        )
        .first()
    ):
        raise RuntimeError("Drain assigned and running work before downgrading to Phase 1")
    with op.batch_alter_table("jobs") as batch:
        batch.drop_index("ix_jobs_worker_status")
        batch.drop_constraint("fk_jobs_worker", type_="foreignkey")
        batch.drop_constraint("jobstatus", type_="check")
        batch.create_check_constraint(
            "jobstatus", "status IN ('queued','running','succeeded','failed','cancelled')"
        )
        for name in (
            "result",
            "finished_at",
            "started_at",
            "assigned_at",
            "assignment_token",
            "worker_id",
        ):
            batch.drop_column(name)
    op.drop_table("workers")
