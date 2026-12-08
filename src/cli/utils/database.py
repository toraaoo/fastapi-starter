"""Database utility functions for CLI commands."""

from __future__ import annotations

import ast
import importlib
import logging
import os
import sys
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urlparse

from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.runtime.environment import EnvironmentContext
from alembic.script import ScriptDirectory
from sqlalchemy import MetaData, create_engine, inspect, pool, text
from sqlalchemy.engine import Engine


# ============================================================================
# Configuration & URL Management
# ============================================================================


def get_database_url(cfg: Config | None = None) -> str:
    """
    Get database URL from environment or Alembic config.

    Priority:
    1. DATABASE_URL environment variable
    2. Alembic config sqlalchemy.url option

    Args:
        cfg: Optional Alembic configuration.

    Returns:
        Database connection URL.

    Raises:
        ValueError: If no database URL is found.
    """
    # Check environment variable first
    url = os.environ.get("DATABASE_URL")
    if url:
        return url

    # Fall back to Alembic config
    if cfg is not None:
        url = cfg.get_main_option("sqlalchemy.url")
        if url and url != "driver://user:pass@localhost/dbname":
            return url

    raise ValueError(
        "Database URL not found. "
        "Set DATABASE_URL environment variable or configure sqlalchemy.url in alembic.ini."
    )


def is_async_url(url: str) -> bool:
    """
    Detect if a database URL uses an async driver.

    Args:
        url: Database connection URL.

    Returns:
        True if the URL uses an async driver, False otherwise.
    """
    parsed = urlparse(url)
    scheme = parsed.scheme.lower()

    async_drivers = {"asyncpg", "aiosqlite", "aiomysql", "asyncmy"}

    if "+" in scheme:
        driver = scheme.split("+", 1)[1]
        return driver in async_drivers

    return False


# ============================================================================
# Database Creation
# ============================================================================


def _get_maintenance_url(url: str) -> str:
    """
    Get a URL pointing to the 'postgres' maintenance database.

    Args:
        url: Original database URL.

    Returns:
        URL for the postgres maintenance database.
    """
    from sqlalchemy.engine import make_url

    parsed_url = make_url(url)
    maintenance_url = parsed_url.set(database="postgres")
    return maintenance_url.render_as_string(hide_password=False)


def check_database_exists(
    url: str,
    *,
    logger: logging.Logger | None = None,
) -> bool | None:
    """
    Check if the target database exists.

    Args:
        url: Database connection URL.
        logger: Optional logger instance.

    Returns:
        True if database exists, False if it doesn't, None if check is not supported.
    """
    import asyncio
    from sqlalchemy.engine import make_url
    from sqlalchemy.ext.asyncio import (
        create_async_engine as sqlalchemy_create_async_engine,
    )

    if logger is None:
        logger = logging.getLogger(__name__)

    parsed_url = make_url(url)
    database_name = parsed_url.database

    if not database_name:
        return None

    # Only PostgreSQL is supported
    dialect = parsed_url.drivername.split("+")[0]
    if dialect not in ("postgresql", "postgres"):
        return None

    maintenance_url = _get_maintenance_url(url)
    is_async = is_async_url(url)

    try:
        if is_async:

            async def async_check():
                engine = sqlalchemy_create_async_engine(
                    maintenance_url, isolation_level="AUTOCOMMIT"
                )
                async with engine.connect() as conn:
                    result = await conn.execute(
                        text("SELECT 1 FROM pg_database WHERE datname=:name"),
                        {"name": database_name},
                    )
                    return result.scalar() is not None

            return asyncio.run(async_check())
        else:
            engine = create_sync_engine(maintenance_url)
            try:
                with engine.connect() as conn:
                    result = conn.execute(
                        text("SELECT 1 FROM pg_database WHERE datname=:name"),
                        {"name": database_name},
                    )
                    return result.scalar() is not None
            finally:
                engine.dispose()

    except Exception as e:
        logger.debug("Failed to check if database exists: %s", e)
        return None


def create_database(
    url: str,
    *,
    logger: logging.Logger | None = None,
) -> bool:
    """
    Create the target database.

    Args:
        url: Database connection URL.
        logger: Optional logger instance.

    Returns:
        True if database was created successfully, False otherwise.
    """
    import asyncio
    from sqlalchemy.engine import make_url
    from sqlalchemy.ext.asyncio import (
        create_async_engine as sqlalchemy_create_async_engine,
    )

    if logger is None:
        logger = logging.getLogger(__name__)

    parsed_url = make_url(url)
    database_name = parsed_url.database

    if not database_name:
        logger.error("No database name found in URL")
        return False

    maintenance_url = _get_maintenance_url(url)
    is_async = is_async_url(url)

    try:
        logger.info("Creating database '%s'...", database_name)

        if is_async:

            async def async_create():
                engine = sqlalchemy_create_async_engine(
                    maintenance_url, isolation_level="AUTOCOMMIT"
                )
                async with engine.connect() as conn:
                    await conn.execute(text(f'CREATE DATABASE "{database_name}"'))

            asyncio.run(async_create())
        else:
            engine = create_sync_engine(maintenance_url)
            try:
                with engine.connect() as conn:
                    conn.execute(text(f'CREATE DATABASE "{database_name}"'))
                    conn.commit()
            finally:
                engine.dispose()

        logger.info("✓ Database '%s' created successfully", database_name)
        return True

    except Exception as e:
        error_msg = str(e).lower()
        if "already exists" in error_msg:
            logger.debug("Database '%s' already exists", database_name)
            return True
        logger.error("Failed to create database '%s': %s", database_name, e)
        return False


# ============================================================================
# Engine Creation
# ============================================================================


def create_sync_engine(url: str) -> Engine:
    """
    Create a synchronous SQLAlchemy engine from a database URL.

    Args:
        url: Database connection URL.

    Returns:
        SQLAlchemy Engine instance.

    Raises:
        ValueError: If the URL specifies an async driver.
    """
    if is_async_url(url):
        raise ValueError(
            f"URL specifies an async driver. Use create_async_engine() instead. "
            f"URL: {url}"
        )

    return create_engine(url, poolclass=pool.NullPool)


def create_async_engine(url: str):
    """
    Create an asynchronous SQLAlchemy engine from a database URL.

    Args:
        url: Database connection URL.

    Returns:
        SQLAlchemy AsyncEngine instance.

    Raises:
        ValueError: If the URL does not specify an async driver.
    """
    if not is_async_url(url):
        raise ValueError(
            f"URL does not specify an async driver. Use create_sync_engine() instead. "
            f"URL: {url}"
        )

    from sqlalchemy.ext.asyncio import create_async_engine as _create_async_engine

    return _create_async_engine(url, poolclass=pool.NullPool)


# ============================================================================
# Model Loading & Discovery
# ============================================================================


def discover_models_module(
    *,
    search_paths: list[str] | None = None,
    logger: logging.Logger | None = None,
) -> str | None:
    """
    Auto-discover models module by searching file system and validating imports.

    Searches for 'models' directory or 'models.py' file in common locations,
    then validates by importing and checking for SQLModel subclasses.

    Args:
        search_paths: Optional custom paths to search. Defaults to common patterns.
        logger: Optional logger for debug output.

    Returns:
        Module path string if found (e.g., 'app.models'), None otherwise.
    """
    if logger is None:
        logger = logging.getLogger(__name__)

    cwd = Path.cwd()
    # Packages sit in the project root (flat layout) or under src/ (src layout).
    roots = [cwd, cwd / "src"]

    # Default search patterns (relative to a root)
    if search_paths is None:
        search_paths = ["models", "app.models"]

        # Also scan for <package>/models directories dynamically
        for root in roots:
            if not root.is_dir():
                continue
            for item in root.iterdir():
                if item.is_dir() and not item.name.startswith("."):
                    models_dir = item / "models"
                    if models_dir.is_dir() and (models_dir / "__init__.py").exists():
                        search_paths.append(f"{item.name}.models")

    for pattern in search_paths:
        module_path = pattern.replace("/", ".").replace("\\", ".")

        for root in roots:
            file_path = root / module_path.replace(".", "/")
            is_package = file_path.is_dir() and (file_path / "__init__.py").exists()
            is_module = file_path.with_suffix(".py").is_file()
            if is_package or is_module:
                break
        else:
            continue

        if _validate_models_module(module_path, logger):
            logger.debug("Discovered models module: %s", module_path)
            return module_path

    return None


def _validate_models_module(module_path: str, logger: logging.Logger) -> bool:
    """
    Validate that a module contains SQLModel subclasses.

    Args:
        module_path: Dotted module path to import.
        logger: Logger for debug output.

    Returns:
        True if module contains SQLModel subclasses, False otherwise.
    """
    try:
        # Ensure cwd is in path for relative imports
        cwd = str(Path.cwd())
        if cwd not in sys.path:
            sys.path.insert(0, cwd)

        module = importlib.import_module(module_path)

        # Check if SQLModel is available and has registered tables
        try:
            from sqlmodel import SQLModel

            if SQLModel.metadata.tables:
                return True
        except ImportError:
            pass

        # Fallback: check for any class that looks like a model
        for attr_name in dir(module):
            attr = getattr(module, attr_name)
            if isinstance(attr, type) and hasattr(attr, "__tablename__"):
                return True

        return False

    except ImportError as e:
        logger.debug("Failed to import %s: %s", module_path, e)
        return False
    except Exception as e:
        logger.debug("Error validating %s: %s", module_path, e)
        return False


def load_models(
    module_path: str | None = None,
    *,
    logger: logging.Logger | None = None,
) -> dict[str, type]:
    """
    Load models from a module and return a name-to-class registry.

    If module_path is not provided, attempts auto-discovery. If discovery
    fails, raises an error with guidance for the user.

    Args:
        module_path: Optional dotted module path (e.g., 'app.models').
        logger: Optional logger instance.

    Returns:
        Dictionary mapping model class names to their classes.

    Raises:
        ValueError: If no models module found or module has no SQLModel subclasses.
    """
    if logger is None:
        logger = logging.getLogger(__name__)

    # Auto-discover if not specified
    if module_path is None:
        module_path = discover_models_module(logger=logger)
        if module_path is None:
            raise ValueError(
                "Could not auto-discover models module. "
                "Please specify the models module path using --models (e.g., --models app.models)"
            )
        logger.info("Auto-discovered models module: %s", module_path)

    # Ensure cwd is in path
    cwd = str(Path.cwd())
    if cwd not in sys.path:
        sys.path.insert(0, cwd)

    # Import the module
    try:
        importlib.import_module(module_path)
    except ImportError as e:
        raise ValueError(f"Failed to import models module '{module_path}': {e}")

    # Build registry from SQLModel subclasses
    try:
        from sqlmodel import SQLModel
    except ImportError:
        raise ValueError(
            "SQLModel is not installed. Install it with: pip install sqlmodel"
        )

    registry: dict[str, type] = {}

    def register_subclasses(base: type) -> None:
        """Recursively register all subclasses."""
        for cls in base.__subclasses__():
            if hasattr(cls, "__tablename__"):
                registry[cls.__name__] = cls
            register_subclasses(cls)

    register_subclasses(SQLModel)

    if not registry:
        raise ValueError(
            f"No SQLModel subclasses found after importing '{module_path}'. "
            "Ensure your models inherit from SQLModel and define __tablename__."
        )

    logger.debug("Loaded %d model(s): %s", len(registry), ", ".join(registry.keys()))
    return registry


# ============================================================================
# Metadata Loading
# ============================================================================


class MetadataPathParser(ast.NodeVisitor):
    """AST visitor to extract imports and target_metadata assignment."""

    def __init__(self):
        self.imports: dict[str, tuple[str, str | None]] = {}
        self.metadata_node: ast.AST | None = None

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        """Track 'from X import Y' statements."""
        if node.module:
            for alias in node.names:
                import_name = alias.asname or alias.name
                self.imports[import_name] = (node.module, alias.name)

    def visit_Import(self, node: ast.Import) -> None:
        """Track 'import X' statements."""
        for alias in node.names:
            import_name = alias.asname or alias.name
            self.imports[import_name] = (alias.name, None)

    def visit_Assign(self, node: ast.Assign) -> None:
        """Find target_metadata assignment."""
        for target in node.targets:
            if isinstance(target, ast.Name) and target.id == "target_metadata":
                self.metadata_node = node.value
                break


def get_target_metadata(cfg: Config) -> MetaData | None:
    """
    Load target metadata from the Alembic environment.

    Parses env.py to extract the target_metadata assignment and dynamically
    imports the metadata object.

    Args:
        cfg: Alembic configuration.

    Returns:
        The metadata object if configured, None otherwise.
    """
    # Get env.py path
    script_location = cfg.get_main_option("script_location", "alembic")
    env_path = Path(script_location) / "env.py"

    if not env_path.exists():
        return None

    try:
        # Parse the source code
        source_code = env_path.read_text()
        tree = ast.parse(source_code)

        # Extract imports and metadata assignment
        parser = MetadataPathParser()
        parser.visit(tree)

        if parser.metadata_node is None:
            return None

        # Resolve the metadata path
        metadata_path = resolve_metadata_path(parser.metadata_node, parser.imports)
        if not metadata_path:
            return None

        # Add project root to sys.path
        project_root = Path(script_location).parent
        if str(project_root) not in sys.path:
            sys.path.insert(0, str(project_root))

        # Import and return the metadata
        return import_metadata_from_path(metadata_path)

    except Exception:
        # Silently fail - metadata not available
        return None


def resolve_metadata_path(
    node: ast.AST, imports: dict[str, tuple[str, str | None]]
) -> list[str] | None:
    """
    Convert an AST node to a dotted path, resolving imports.

    Examples:
        - Base.metadata -> ['Base', 'metadata']
        - mymodel.Base.metadata -> ['mymodel', 'Base', 'metadata']
        - metadata -> ['metadata']

    Args:
        node: AST node representing the metadata value
        imports: Dictionary mapping import names to their module paths

    Returns:
        List of path components or None if not resolvable
    """
    if isinstance(node, ast.Attribute):
        path_parts = []
        current = node

        # Walk backwards through the attribute chain
        while isinstance(current, ast.Attribute):
            path_parts.insert(0, current.attr)
            current = current.value

        # Resolve the base name
        if isinstance(current, ast.Name):
            base_parts = resolve_name_import(current.id, imports)
            return base_parts + path_parts

        return path_parts

    elif isinstance(node, ast.Name):
        return resolve_name_import(node.id, imports)

    return None


def resolve_name_import(
    name: str, imports: dict[str, tuple[str, str | None]]
) -> list[str]:
    """
    Resolve a simple name, checking if it's an import.

    Args:
        name: The name to resolve
        imports: Dictionary mapping import names to their module paths

    Returns:
        List of path components
    """
    if name in imports:
        module_path, imported_name = imports[name]
        if imported_name:
            # from X import Y case
            return [module_path, imported_name]
        else:
            # import X case
            return [module_path]

    return [name]


def import_metadata_from_path(path_parts: list[str]) -> MetaData | None:
    """
    Dynamically import and return the metadata object from a dotted path.

    Args:
        path_parts: List of path components, e.g., ['myapp', 'models', 'Base', 'metadata']

    Returns:
        The MetaData object if found, None otherwise.
    """
    if not path_parts:
        return None

    # Try progressively shorter module paths
    for split_point in range(len(path_parts), 0, -1):
        module_path = ".".join(path_parts[:split_point])

        try:
            module = importlib.import_module(module_path)

            # Navigate through remaining attributes
            obj = module
            for attr_name in path_parts[split_point:]:
                obj = getattr(obj, attr_name)

            if isinstance(obj, MetaData):
                return obj

        except (ImportError, AttributeError, ModuleNotFoundError):
            continue

    return None


# ============================================================================
# Schema Operations
# ============================================================================


def detect_destructive_changes(
    connection,
    target_metadata: MetaData,
) -> list[dict[str, Any]]:
    """
    Compare database schema with target metadata and detect destructive changes.

    This function works with a connection object (not an engine) so it can be
    used with both sync and async engines via run_sync().

    Args:
        connection: SQLAlchemy connection (sync).
        target_metadata: Target schema metadata.

    Returns:
        List of changes that would cause data loss.
    """
    destructive_types = {"remove_table", "remove_column", "modify_type"}
    destructive_changes = []

    context = MigrationContext.configure(connection)
    diff = compare_metadata(context, target_metadata)

    for change in diff:
        change_type = change[0]
        if change_type in destructive_types:
            destructive_changes.append(
                {
                    "type": change_type,
                    "details": change,
                }
            )

    return destructive_changes


def apply_schema_changes(
    connection,
    target_metadata: MetaData,
    logger: logging.Logger | None = None,
) -> None:
    """
    Apply schema changes to match target metadata using Alembic's autogenerate.
    This leverages Alembic's full autogenerate capabilities to detect and apply
    all schema changes without creating migration files or recording revisions.

    This function works with a connection object (not an engine) so it can be
    used with both sync and async engines via run_sync().

    Args:
        connection: SQLAlchemy connection (sync).
        target_metadata: Target schema metadata.
        logger: Optional logger instance.
    """
    if logger is None:
        logger = logging.getLogger(__name__)

    from alembic.operations import Operations
    from alembic.operations.ops import MigrateOperation
    from alembic.migration import MigrationContext
    from alembic.autogenerate import produce_migrations

    context = MigrationContext.configure(
        connection,
        opts={
            "compare_type": True,
            "compare_server_default": True,
            "include_schemas": False,
            "target_metadata": target_metadata,
            "as_sql": False,
            "transaction_per_migration": False,
        },
    )

    migrations = produce_migrations(context, target_metadata)

    if not migrations.upgrade_ops or not migrations.upgrade_ops.ops:
        logger.info("No schema changes detected")
        return

    def count_operations(ops_container: MigrateOperation) -> int:
        count = 0
        if hasattr(ops_container, "ops"):
            for op in ops_container.ops:
                if hasattr(op, "ops"):
                    count += count_operations(op)
                else:
                    count += 1
        return count

    total_ops = count_operations(migrations.upgrade_ops)
    logger.info("Detected %d operation(s)", total_ops)

    # Collect all leaf operations
    def collect_operations(ops_container: MigrateOperation) -> list:
        """Collect all leaf operations from the tree."""
        operations = []
        if not hasattr(ops_container, "ops"):
            return operations

        for op in ops_container.ops:
            if hasattr(op, "ops"):
                operations.extend(collect_operations(op))
            else:
                operations.append(op)
        return operations

    all_operations = collect_operations(migrations.upgrade_ops)

    # Create a fresh Operations object bound to the context
    ops = Operations(context)

    applied_count = 0
    skipped_count = 0

    for operation in all_operations:
        op_name = operation.__class__.__name__
        op_desc = str(operation)
        logger.info("  Applying %s: %s...", op_name, op_desc[:80])

        try:
            # Use a savepoint for each operation so failures don't abort the whole transaction
            # This is critical for PostgreSQL which aborts transactions on any error
            savepoint = connection.begin_nested()
            try:
                ops.invoke(operation)
                savepoint.commit()
                applied_count += 1
            except Exception as e:
                savepoint.rollback()
                error_msg = str(e).lower()
                # Handle idempotency for common cases
                if any(
                    phrase in error_msg
                    for phrase in [
                        "already exists",
                        "duplicate",
                        "does not exist",
                    ]
                ):
                    logger.warning("  ⊘ Skipped (already applied): %s", op_name)
                    skipped_count += 1
                else:
                    logger.error("  ✗ Failed: %s", op_name)
                    raise
        except Exception as e:
            logger.error("✗ Error applying schema changes: %s", e)
            raise

    if applied_count > 0:
        logger.info(
            "✓ Applied %d operation(s), skipped %d", applied_count, skipped_count
        )
    elif skipped_count > 0:
        logger.info("✓ All %d operation(s) already applied", skipped_count)
    else:
        logger.info("✓ Schema is up to date")


def attach_audit_triggers(
    connection,
    target_metadata: MetaData,
    logger: logging.Logger | None = None,
) -> list[str]:
    """
    Attach the audit triggers to every audited table that lacks them, as
    ``migrations/env.py`` does after an Alembic upgrade.

    Runs ``app.core.audit.schema.ensure_audit_triggers`` on the given
    connection, so it shares the caller's transaction. Idempotent; skips
    non-PostgreSQL databases and projects without the audit module.

    Args:
        connection: SQLAlchemy connection (sync).
        target_metadata: Target schema metadata.
        logger: Optional logger instance.

    Returns:
        The tables a trigger was attached to.
    """
    if logger is None:
        logger = logging.getLogger(__name__)

    if connection.dialect.name != "postgresql":
        return []

    try:
        from app.core.audit.schema import ensure_audit_triggers
    except ModuleNotFoundError as exc:
        if exc.name not in {
            "app",
            "app.core",
            "app.core.audit",
            "app.core.audit.schema",
        }:
            raise
        logger.debug("Audit module not found; skipping audit triggers")
        return []

    attached = ensure_audit_triggers(connection, target_metadata.tables)
    if attached:
        logger.info("Audit trigger attached to: %s", ", ".join(attached))
    return attached


def drop_all_objects(connection) -> None:
    """
    Drop all tables and schema objects from the database.

    Args:
        connection: SQLAlchemy connection.
    """
    dialect_name = connection.dialect.name

    if dialect_name == "postgresql":
        connection.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        connection.execute(text("CREATE SCHEMA public"))
        connection.execute(text("GRANT ALL ON SCHEMA public TO public"))
    else:
        inspector_obj = inspect(connection)
        tables = inspector_obj.get_table_names()

        for table in tables:
            connection.execute(text(f"DROP TABLE IF EXISTS {table} CASCADE"))


def truncate_all_tables(connection) -> None:
    """
    Truncate all tables in the database, removing all data but keeping structure.

    Args:
        connection: SQLAlchemy connection.
    """
    dialect_name = connection.dialect.name
    inspector_obj = inspect(connection)
    # Kept: the migration state, and the audit log, which records this reset
    # through the audit_truncate triggers. audit_logs is append-only: its
    # audit_logs_no_truncate trigger would refuse a TRUNCATE here (nothing
    # references it by foreign key, so CASCADE never reaches it). Clearing it
    # on purpose means setting <slug>.audit_off to 'on' for that transaction,
    # which also turns off the audit triggers, so the reset is then unrecorded.
    tables = [
        table
        for table in inspector_obj.get_table_names()
        if table not in {"alembic_version", "audit_logs"}
    ]

    if not tables:
        return

    # Names come from the database inspector; quote them as identifiers.
    quote = connection.dialect.identifier_preparer.quote

    if dialect_name == "postgresql":
        # Use TRUNCATE with CASCADE to handle foreign keys
        tables_str = ", ".join(quote(table) for table in tables)
        connection.execute(
            text(f"TRUNCATE TABLE {tables_str} RESTART IDENTITY CASCADE")  # nosec B608
        )
    else:
        # For other databases, disable FK checks and delete
        if dialect_name == "mysql":
            connection.execute(text("SET FOREIGN_KEY_CHECKS = 0"))
        elif dialect_name == "sqlite":
            connection.execute(text("PRAGMA foreign_keys = OFF"))

        for table in tables:
            connection.execute(text(f"DELETE FROM {quote(table)}"))  # nosec B608

        if dialect_name == "mysql":
            connection.execute(text("SET FOREIGN_KEY_CHECKS = 1"))
        elif dialect_name == "sqlite":
            connection.execute(text("PRAGMA foreign_keys = ON"))


def is_alembic_initialized(
    *,
    config_file: str = "alembic.ini",
    script_location: Optional[str] = None,
) -> bool:
    """
    Check if Alembic environment is initialized.

    Args:
        config_file: Path to Alembic config file.
        script_location: Optional override for script location. If not provided,
            will be read from the config file.

    Returns:
        True if both config file and script directory exist.
    """
    if not os.path.exists(config_file):
        return False

    try:
        cfg = Config(config_file)
        if script_location is None:
            script_location = cfg.get_main_option("script_location", "alembic")

        if script_location:
            config_dir = os.path.dirname(os.path.abspath(config_file))
            script_location = script_location.replace("%(here)s", config_dir)
            script_path = os.path.normpath(script_location)
            return os.path.isdir(script_path)
    except Exception:
        return False


def get_alembic_config(
    *,
    config_file: str = "alembic.ini",
    script_location: Optional[str] = None,
    logger: Optional[logging.Logger] = None,
    database_url: Optional[str] = None,
    load_env: bool = True,
) -> Config:
    """
    Build an Alembic Config with proper env.py configuration loading.

    Args:
        config_file: Path to Alembic config file.
        script_location: Optional override for script location. If not provided,
            will be read from the config file.
        logger: Optional logger instance to attach to config.
        database_url: Optional database URL. If not provided, reads from
            DATABASE_URL environment variable, then tries env.py.
        load_env: Whether to load and execute env.py for dynamic config.

    Returns:
        Configured Alembic Config instance with all settings applied.

    Examples:
        Basic usage:
        >>> cfg = get_alembic_config(config_file="alembic.ini")

        With explicit database URL:
        >>> cfg = get_alembic_config(
        ...     config_file="alembic.ini",
        ...     database_url="postgresql://user:pass@localhost/db"
        ... )

        With custom script location:
        >>> cfg = get_alembic_config(
        ...     config_file="alembic.ini",
        ...     script_location="custom_migrations"
        ... )
    """
    cfg = Config(config_file)

    if script_location is not None:
        cfg.set_main_option("script_location", script_location)

    if load_env:
        import io
        import sys

        try:
            script = ScriptDirectory.from_config(cfg)

            # Execute env.py in a context that won't run migrations
            # but will allow it to modify the config.
            # Suppress stdout to hide SQL output like 'BEGIN;' from offline mode.
            old_stdout = sys.stdout
            sys.stdout = io.StringIO()
            try:
                with EnvironmentContext(
                    cfg,
                    script,
                    as_sql=True,
                ):
                    script.run_env()
            finally:
                sys.stdout = old_stdout

        except Exception:
            pass

    # Priority: explicit param > env var > env.py > alembic.ini
    # Explicit parameters override everything, including env.py
    url = database_url or os.environ.get("DATABASE_URL")

    if url:
        cfg.set_main_option("sqlalchemy.url", url)

    if logger:
        cfg.attributes["logger"] = logger

    return cfg
