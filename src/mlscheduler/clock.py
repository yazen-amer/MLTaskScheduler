"""Lease authority is database time read AFTER acquiring ownership locks."""

from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session


def database_now(session: Session) -> datetime:
    expression = (
        func.clock_timestamp()
        if session.bind.dialect.name == "postgresql"
        else func.current_timestamp()
    )
    value = session.scalar(select(expression))
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value


def utc(value: datetime) -> datetime:
    # SQLite drops timezone info; deployment uses timestamptz on PostgreSQL.
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value
