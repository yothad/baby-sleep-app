"""Alembic environment. DB URL comes from app settings (.env), not alembic.ini."""

from logging.config import fileConfig
from typing import Any

from alembic import context
from sqlalchemy import Connection

from baby_sleep.config import get_settings
from baby_sleep.db import make_engine
from baby_sleep.models import Base, UTCDateTime

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def _render_item(type_: str, obj: object, autogen_context: Any) -> str | bool:
    """Write our custom UTCDateTime as plain sa.DateTime(timezone=True) in migrations,
    so migration files never import app code."""
    if type_ == "type" and isinstance(obj, UTCDateTime):
        return "sa.DateTime(timezone=True)"
    return False


def _url() -> str:
    # Lets tests / scripts override with:  alembic -x url=sqlite:///... upgrade head
    return context.get_x_argument(as_dictionary=True).get("url") or get_settings().database_url


def run_migrations_offline() -> None:
    context.configure(
        url=_url(),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        render_as_batch=True,
        render_item=_render_item,
    )
    with context.begin_transaction():
        context.run_migrations()


def _sqlite_foreign_keys_off(connection: Connection) -> None:
    """SQLite only: switch foreign-key enforcement off while migrations run.

    The app's engine turns it on (db.py), but SQLite can't alter most columns in place:
    batch mode copies the table, DROPs the old one and renames the copy. With foreign
    keys on, that DROP cascades and deletes every child row (members, sleeps, stats);
    QA caught this in PR #63. Alembic's docs recommend turning them off for batch mode.
    The PRAGMA is ignored inside a transaction, so it runs before Alembic starts one,
    and it only affects this migration connection (the app opens its own).
    """
    if connection.dialect.name == "sqlite":
        connection.exec_driver_sql("PRAGMA foreign_keys=OFF")
        connection.commit()


def _sqlite_check_foreign_keys(connection: Connection) -> None:
    """SQLite only: after migrating with foreign keys off, report rows that point at a
    parent row that doesn't exist (what enforcement would have refused).

    This is a warning light, not a safety net: it runs after the revision is applied,
    and SQLite DDL isn't transactional here, so nothing is rolled back. It also reports
    rows that were already broken before this migration ran.
    """
    if connection.dialect.name == "sqlite":
        broken = connection.exec_driver_sql("PRAGMA foreign_key_check").fetchall()
        if broken:
            raise RuntimeError(
                "Foreign-key check after migrating found rows pointing at missing parents "
                "(the migration is already applied; these rows may be older). "
                f"First ones (table, rowid, parent table, fk index): {broken[:5]}. "
                "See them all with: sqlite3 <db file> 'PRAGMA foreign_key_check'"
            )


def run_migrations_online() -> None:
    engine = make_engine(_url())
    with engine.connect() as connection:
        _sqlite_foreign_keys_off(connection)
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            compare_type=True,
            # SQLite can't ALTER most things; batch mode recreates tables safely.
            render_as_batch=True,
            render_item=_render_item,
        )
        with context.begin_transaction():
            context.run_migrations()
        _sqlite_check_foreign_keys(connection)
    engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
