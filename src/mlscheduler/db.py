from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, sessionmaker


class Base(DeclarativeBase):
    pass


def make_engine(url: str, settings=None):
    options = {"pool_pre_ping": True}
    if settings is not None and url.startswith("postgresql"):
        options.update(
            pool_timeout=settings.database_pool_timeout_seconds,
            connect_args={
                "connect_timeout": settings.database_pool_timeout_seconds,
                "options": (
                    f"-c statement_timeout={settings.database_statement_timeout_ms} "
                    f"-c lock_timeout={settings.database_lock_timeout_ms}"
                ),
            },
        )
    return create_engine(url, **options)


def make_session_factory(engine):
    return sessionmaker(engine, expire_on_commit=False)
