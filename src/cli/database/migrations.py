import asyncio
from logging import Logger

from alembic import command as alembic_command
from alembic.config import Config

from ..utils.database import (
    apply_schema_changes,
    attach_audit_triggers,
    check_database_exists,
    create_async_engine,
    create_database,
    create_sync_engine,
    detect_destructive_changes,
    drop_all_objects,
    get_database_url,
    get_target_metadata,
    is_async_url,
)
from ..utils.logging import confirm, status_step


def generate_dev_migration(
    *,
    name: str | None,
    create_only: bool,
    skip_seed: bool,
    cfg: Config,
    logger: Logger,
) -> None:
    """
    Generate a revision (autogenerate) and optionally apply it to head.
    """
    message = name or "auto"

    with status_step(
        f"Generating migration: {message}", success=f"Migration generated: {message}"
    ):
        alembic_command.revision(cfg, message=message, autogenerate=True)
        logger.info("Migration file created with message: %s", message)

    if create_only:
        return

    with status_step("Applying migration", success="Migration applied"):
        alembic_command.upgrade(cfg, "head")

    if skip_seed:
        logger.info("Skipping seed after migration")
    else:
        logger.info("Seed step not yet implemented; skipping")


def push_migrations(*, cfg: Config, logger: Logger) -> None:
    """
    Apply all pending migrations to head.
    """
    with status_step("Applying migrations", success="Migrations applied"):
        alembic_command.upgrade(cfg, "head")


def reset_database(
    *,
    skip_seed: bool,
    cfg: Config,
    logger: Logger,
) -> None:
    """
    Drop all tables and types, then recreate them by running migrations to head.
    Handles both sync and async database connections.
    """
    logger.info("Resetting database...")

    url = get_database_url(cfg)
    is_async = is_async_url(url)

    with status_step(
        "Dropping all database objects", success="Database objects dropped"
    ):
        if is_async:

            async def async_reset():
                engine = create_async_engine(url)
                async with engine.begin() as connection:
                    await connection.run_sync(drop_all_objects)
                await engine.dispose()

            asyncio.run(async_reset())
        else:
            engine = create_sync_engine(url)
            with engine.begin() as connection:
                drop_all_objects(connection)
            engine.dispose()

    with status_step("Applying migrations", success="Migrations applied"):
        alembic_command.upgrade(cfg, "head")

    if skip_seed:
        logger.info("Skipping seed after reset")
    else:
        logger.info("Seed step not yet implemented; skipping")


def _apply_schema(connection, target_metadata, logger: Logger) -> None:
    """Apply the schema diff, then attach the audit triggers in the same
    transaction (like ``migrations/env.py`` after an upgrade). The triggers are
    ensured even when there is no diff, so an existing database gets them."""
    apply_schema_changes(connection, target_metadata, logger=logger)
    attach_audit_triggers(connection, target_metadata, logger=logger)


def push_schema(
    *,
    force_reset: bool,
    accept_data_loss: bool,
    create_db: bool = False,
    cfg: Config,
    logger: Logger,
    target_metadata=None,
) -> bool:
    """
    Push schema state directly to the database without using migrations.
    Similar to Prisma's db push command.
    Supports both sync and async database engines.

    Args:
        force_reset: Reset the database before pushing.
        accept_data_loss: Accept changes that may cause data loss.
        create_db: Create database if it doesn't exist (skip confirmation).
        cfg: Alembic configuration.
        logger: Logger instance.
        target_metadata: Optional SQLAlchemy MetaData object. If not provided,
            will be loaded from env.py via get_target_metadata.

    Returns:
        True if schema was pushed successfully, False otherwise.
    """
    # Load target metadata if not provided
    if target_metadata is None:
        target_metadata = get_target_metadata(cfg)

    if target_metadata is None:
        logger.warning(
            "No target_metadata found in env.py. "
            "Set target_metadata to your model's Base.metadata for schema sync."
        )
        logger.info("Falling back to migration-based push")
        push_migrations(cfg=cfg, logger=logger)
        return True

    # Get database configuration
    url = get_database_url(cfg)
    is_async = is_async_url(url)

    # Check if database exists, create if needed (with confirmation unless --create-db)
    db_exists = check_database_exists(url, logger=logger)
    if db_exists is False:
        if not create_db and not confirm("Database does not exist. Create it now?"):
            logger.error("Aborted: database does not exist")
            return False
        if not create_database(url, logger=logger):
            return False

    # Handle async databases
    if is_async:

        async def execute():
            engine = create_async_engine(url)
            try:
                if force_reset:
                    with status_step("Resetting database", success="Database reset"):
                        async with engine.begin() as connection:
                            await connection.run_sync(drop_all_objects)

                    with status_step("Creating schema", success="Schema created"):
                        async with engine.begin() as connection:
                            await connection.run_sync(
                                lambda conn: _apply_schema(
                                    conn, target_metadata, logger
                                )
                            )
                    return True

                async with engine.connect() as connection:
                    destructive_changes = await connection.run_sync(
                        lambda conn: detect_destructive_changes(conn, target_metadata)
                    )

                if destructive_changes and not accept_data_loss:
                    logger.warning("Schema changes would cause data loss:")
                    for change in destructive_changes:
                        logger.warning("  - %s: %s", change["type"], change["details"])

                    if not confirm("Do you want to continue despite data loss?"):
                        logger.error("Aborted by user.")
                        return False

                    logger.info("Proceeding with destructive changes...")

                with status_step("Pushing schema to database", success="Schema pushed"):
                    async with engine.begin() as connection:
                        await connection.run_sync(
                            lambda conn: _apply_schema(conn, target_metadata, logger)
                        )

                if destructive_changes:
                    logger.warning("Applied changes that may have caused data loss")

                return True

            finally:
                await engine.dispose()

        return asyncio.run(execute())

    engine = create_sync_engine(url)
    try:
        if force_reset:
            with status_step("Resetting database", success="Database reset"):
                with engine.begin() as connection:
                    drop_all_objects(connection)

            with status_step("Creating schema", success="Schema created"):
                with engine.begin() as connection:
                    _apply_schema(connection, target_metadata, logger)
            return True

        with engine.connect() as connection:
            destructive_changes = detect_destructive_changes(
                connection, target_metadata
            )
            if destructive_changes and not accept_data_loss:
                logger.warning("Schema changes would cause data loss:")
                for change in destructive_changes:
                    logger.warning("  - %s: %s", change["type"], change["details"])

                if not confirm("Do you want to continue despite data loss?"):
                    logger.error("Aborted by user.")
                    return False

                logger.info("Proceeding with destructive changes...")

        # Apply schema changes
        with status_step("Pushing schema to database", success="Schema pushed"):
            with engine.begin() as connection:
                _apply_schema(connection, target_metadata, logger)

        if destructive_changes:
            logger.warning("Applied changes that may have caused data loss")

        return True

    finally:
        engine.dispose()
