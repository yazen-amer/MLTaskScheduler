"""Persistent round-robin state and a priority queue index."""

import sqlalchemy as sa
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade():
    table = op.create_table(
        "scheduler_state",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("last_worker_id", sa.Uuid(), nullable=True),
        sa.CheckConstraint("id = 1", name="scheduler_singleton"),
    )
    op.bulk_insert(table, [{"id": 1, "last_worker_id": None}])
    op.create_index("ix_jobs_priority_queue", "jobs", ["status", "priority", "created_at", "id"])


def downgrade():
    op.drop_index("ix_jobs_priority_queue", table_name="jobs")
    op.drop_table("scheduler_state")
