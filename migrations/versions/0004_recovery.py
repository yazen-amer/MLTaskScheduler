"""Durable attempts, leased worker incarnations, retry budgets and idempotency."""

import sqlalchemy as sa
from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade():
    if (
        op.get_bind()
        .execute(sa.text("SELECT 1 FROM jobs WHERE status IN ('assigned','running') LIMIT 1"))
        .first()
    ):
        raise RuntimeError("Stop scheduler and drain Phase 3 workers before upgrading to 0004")
    with op.batch_alter_table("jobs") as batch:
        batch.drop_constraint("jobstatus", type_="check")
        batch.alter_column(
            "status", existing_type=sa.String(9), type_=sa.String(10), existing_nullable=False
        )
        batch.create_check_constraint(
            "jobstatus",
            "status IN "
            "('queued','assigned','running','cancelling','succeeded','failed','cancelled')",
        )
        batch.add_column(
            sa.Column("max_attempts", sa.Integer(), nullable=False, server_default="3")
        )
        batch.add_column(
            sa.Column("attempt_count", sa.Integer(), nullable=False, server_default="0")
        )
        batch.add_column(sa.Column("next_eligible_at", sa.DateTime(timezone=True), nullable=True))
        batch.add_column(sa.Column("idempotency_key", sa.String(128), nullable=True))
        batch.add_column(sa.Column("request_hash", sa.String(64), nullable=True))
        batch.create_unique_constraint("job_idempotency_key", ["idempotency_key"])
        batch.create_check_constraint(
            "job_attempt_budget",
            "max_attempts >= 1 AND max_attempts <= 5 "
            "AND attempt_count >= 0 AND attempt_count <= max_attempts",
        )
    with op.batch_alter_table("workers") as batch:
        batch.add_column(sa.Column("last_heartbeat_at", sa.DateTime(timezone=True), nullable=True))
        batch.add_column(sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True))
        batch.add_column(
            sa.Column("retired", sa.Boolean(), nullable=False, server_default=sa.false())
        )
        batch.add_column(
            sa.Column("heartbeat_sequence", sa.Integer(), nullable=False, server_default="0")
        )
    op.execute(
        "UPDATE workers SET retired = true, accepting = false, expires_at = CURRENT_TIMESTAMP"
    )
    op.create_table(
        "attempts",
        sa.Column("token", sa.Uuid(), primary_key=True),
        sa.Column("job_id", sa.Uuid(), sa.ForeignKey("jobs.id"), nullable=False),
        sa.Column("worker_id", sa.Uuid(), sa.ForeignKey("workers.id"), nullable=False),
        sa.Column("number", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("assigned_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("error", sa.String(2048), nullable=True),
        sa.Column("report_hash", sa.String(64), nullable=True),
        sa.UniqueConstraint("job_id", "number", name="attempt_number_unique"),
        sa.CheckConstraint("number >= 1", name="positive_attempt_number"),
        sa.CheckConstraint(
            "status IN ('assigned','running','succeeded','failed','expired','cancelled')",
            name="attempt_status",
        ),
    )
    op.create_index("ix_attempts_job", "attempts", ["job_id"])


def downgrade():
    if (
        op.get_bind()
        .execute(
            sa.text(
                "SELECT 1 FROM jobs WHERE status IN ('assigned','running','cancelling') LIMIT 1"
            )
        )
        .first()
    ):
        raise RuntimeError("Drain all executions before downgrading recovery schema")
    op.drop_table("attempts")
    with op.batch_alter_table("workers") as batch:
        for name in ("heartbeat_sequence", "retired", "expires_at", "last_heartbeat_at"):
            batch.drop_column(name)
    with op.batch_alter_table("jobs") as batch:
        batch.drop_constraint("job_attempt_budget", type_="check")
        batch.drop_constraint("job_idempotency_key", type_="unique")
        batch.drop_constraint("jobstatus", type_="check")
        batch.alter_column(
            "status", existing_type=sa.String(10), type_=sa.String(9), existing_nullable=False
        )
        batch.create_check_constraint(
            "jobstatus",
            "status IN ('queued','assigned','running','succeeded','failed','cancelled')",
        )
        for name in (
            "max_attempts",
            "attempt_count",
            "next_eligible_at",
            "idempotency_key",
            "request_hash",
        ):
            batch.drop_column(name)
