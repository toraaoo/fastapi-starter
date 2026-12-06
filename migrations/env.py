import asyncio
from logging import getLogger

from alembic import context
from sqlalchemy import make_url, text, Connection
from sqlalchemy.ext.asyncio import create_async_engine
from sqlmodel import SQLModel
import alembic_postgresql_enum  # noqa: F401  # needed to ensure custom enum types are registered

from app.core import settings
from app.core.audit.context import (
    SETTING_NAME as AUDIT_SETTING_NAME,
    SOURCE_MIGRATION,
    AuditContext,
)
from app.core.audit.schema import ensure_audit_triggers
from app.models import *  # noqa: F401, F403

logger = getLogger(__name__)

# this is the Alembic Config object, which provides
# access to the values within the .ini file in use.
config = context.config


# Interpret the config file for Python logging.
# This line sets up loggers basically.
# if config.config_file_name is not None:
# fileConfig(config.config_file_name)

# add your model's MetaData object here
# for 'autogenerate' support
# from myapp import mymodel
# target_metadata = mymodel.Base.metadata
target_metadata = SQLModel.metadata

# other values from the config, defined by the needs of env.py,
# can be acquired:
# my_important_option = config.get_main_option("my_important_option")
# ... etc.
database_url = settings.database.url
config.set_main_option("sqlalchemy.url", database_url)


def run_migrations_offline() -> None:
    """Run migrations in 'offline' mode.

    This configures the context with just a URL
    and not an Engine, though an Engine is acceptable
    here as well.  By skipping the Engine creation
    we don't even need a DBAPI to be available.

    Calls to context.execute() here emit the given string to the
    script output.

    """
    context.configure(
        url=database_url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )

    with context.begin_transaction():
        context.run_migrations()


async def create_database():
    """Create the database if it does not exist."""
    url_obj = make_url(database_url)
    db_name = url_obj.database
    admin_url = url_obj.set(database="postgres")

    engine = create_async_engine(admin_url, isolation_level="AUTOCOMMIT", future=True)

    async with engine.connect() as conn:
        result = await conn.execute(
            text("SELECT 1 FROM pg_database WHERE datname=:name"), {"name": db_name}
        )

        exists = result.scalar() is not None

        if not exists:
            await conn.execute(text(f'CREATE DATABASE "{db_name}"'))
            logger.info(f"Database '{db_name}' created.")
        else:
            logger.info(f"Database '{db_name}' already exists. Skipping creation.")


def do_migrations(connection: Connection):
    context.configure(connection=connection, target_metadata=target_metadata)

    with context.begin_transaction():
        # Rows a data migration changes are audited as source "migration".
        connection.execute(
            text("SELECT set_config(:name, :value, true)"),
            {
                "name": AUDIT_SETTING_NAME,
                "value": AuditContext(source=SOURCE_MIGRATION).to_setting(),
            },
        )
        context.run_migrations()
        # Audit any table added since the audit migration (core/audit/tables.py).
        attached = ensure_audit_triggers(connection, target_metadata.tables)
        if attached:
            logger.info(f"Audit trigger attached to: {', '.join(attached)}")


async def run_migrations_online() -> None:
    """Run migrations in 'online' mode.

    In this scenario we need to create an Engine
    and associate a connection with the context.

    """
    await create_database()

    connectable = create_async_engine(database_url, echo=False, future=True)

    async with connectable.connect() as connection:
        await connection.run_sync(do_migrations)


if context.is_offline_mode():
    run_migrations_offline()
else:
    asyncio.run(run_migrations_online())
