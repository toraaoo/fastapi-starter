import click

from . import (
    AlembicTemplate,
    generate_dev_migration,
    init_alembic_env,
    push_migrations,
    push_schema,
    reset_database,
)
from ..utils.database import get_alembic_config, is_alembic_initialized
from ..utils.logging import confirm, get_logger


@click.group(
    name="database", help="Database workflows: migrate, pull, push, execute SQL, seed."
)
@click.pass_context
def cli(ctx: click.Context):
    ctx.ensure_object(dict)
    if "logger" not in ctx.obj:
        parent_logger = (
            ctx.parent.obj.get("logger") if ctx.parent and ctx.parent.obj else None
        )
        ctx.obj["logger"] = parent_logger or get_logger(__name__)


@cli.command("init", help="Initialize Alembic environment.")
@click.option(
    "--directory",
    "-d",
    default="alembic",
    show_default=True,
    help="Target directory for Alembic environment.",
)
@click.option(
    "--template",
    "-t",
    type=click.Choice([t.value for t in AlembicTemplate], case_sensitive=False),
    default=AlembicTemplate.GENERIC.value,
    show_default=True,
    help="Alembic template name.",
)
@click.option(
    "--package",
    is_flag=True,
    help="Write an __init__.py file to the script location.",
)
@click.pass_context
def init(ctx: click.Context, directory: str, template: str, package: bool):
    log = ctx.obj["logger"]
    template_enum = AlembicTemplate(template.lower())
    init_alembic_env(
        directory=directory, template=template_enum, package=package, logger=log
    )


@cli.group(help="Migration workflows.")
@click.pass_context
def migrate(ctx: click.Context):
    ctx.ensure_object(dict)
    if "logger" not in ctx.obj:
        parent_logger = (
            ctx.parent.obj.get("logger") if ctx.parent and ctx.parent.obj else None
        )
        ctx.obj["logger"] = parent_logger or get_logger(__name__)


@migrate.command("dev", help="Generate a migration and optionally apply it to dev DB.")
@click.option("-n", "--name", help="Migration name.")
@click.option("-c", "--create-only", is_flag=True, help="Only create migration file.")
@click.option("-s", "--skip-seed", is_flag=True, help="Skip seeding after migration.")
@click.pass_context
def migrate_dev(
    ctx: click.Context, name: str | None, create_only: bool, skip_seed: bool
):
    log = ctx.obj["logger"]
    if not is_alembic_initialized():
        log.error("Alembic environment not initialized. Run 'database init' first.")
        raise click.UsageError(
            "Alembic not initialized. Run 'cli database init' to initialize."
        )
    log.info(
        "Generating dev migration (name=%s, create_only=%s, skip_seed=%s)",
        name,
        create_only,
        skip_seed,
    )
    cfg = get_alembic_config(logger=log)
    generate_dev_migration(
        name=name, create_only=create_only, skip_seed=skip_seed, cfg=cfg, logger=log
    )


@migrate.command("push", help="Apply all pending Alembic migrations to the target DB.")
@click.pass_context
def migrate_push(ctx: click.Context):
    log = ctx.obj["logger"]
    if not is_alembic_initialized():
        log.error("Alembic environment not initialized. Run 'database init' first.")
        raise click.UsageError(
            "Alembic not initialized. Run 'cli database init' to initialize."
        )
    cfg = get_alembic_config(logger=log)
    push_migrations(cfg=cfg, logger=log)


@migrate.command("reset", help="Drop, recreate, and migrate the database (dev usage).")
@click.option("-f", "--force", is_flag=True, help="Skip confirmation prompt.")
@click.option("-s", "--skip-seed", is_flag=True, help="Skip seeding after migration.")
@click.pass_context
def migrate_reset(ctx: click.Context, force: bool, skip_seed: bool):
    log = ctx.obj["logger"]
    if not is_alembic_initialized():
        log.error("Alembic environment not initialized. Run 'database init' first.")
        raise click.UsageError(
            "Alembic not initialized. Run 'cli database init' to initialize."
        )

    if not force:
        if not confirm(
            "This will drop all tables and recreate them. Are you sure you want to continue?",
            default=False,
        ):
            log.info("Reset cancelled by user")
            raise click.Abort()

    cfg = get_alembic_config(logger=log)
    reset_database(skip_seed=skip_seed, cfg=cfg, logger=log)


@cli.command("pull", help="Introspect the database into schema.snapshot.json.")
@click.option("-f", "--force", is_flag=True, help="Overwrite existing snapshot.")
@click.option(
    "-p", "--print", "should_print", is_flag=True, help="Print snapshot to stdout."
)
@click.pass_context
def pull(ctx: click.Context, force: bool, should_print: bool):
    log = ctx.obj["logger"]
    log.info("Pulling schema (force=%s, print=%s)", force, should_print)


@cli.command("push", help="Push schema state to the database without using migrations.")
@click.option(
    "--force-reset", is_flag=True, help="Reset database before pushing schema."
)
@click.option(
    "--accept-data-loss", is_flag=True, help="Accept changes that may cause data loss."
)
@click.option(
    "--init",
    "create_db",
    is_flag=True,
    help="Create database if it doesn't exist (skip confirmation).",
)
@click.option(
    "-m",
    "--models",
    "models_path",
    default=None,
    help="Models module path (e.g., app.models). Auto-discovers if not specified.",
)
@click.pass_context
def push(
    ctx: click.Context,
    force_reset: bool,
    accept_data_loss: bool,
    create_db: bool,
    models_path: str | None,
):
    """
    Push schema state directly to the database without creating migration files.
    Creates the database/tables if they don't exist.

    This command is useful for prototyping and local development when you
    don't need to version schema changes.
    """
    from ..utils.database import load_models

    log = ctx.obj["logger"]
    if not is_alembic_initialized():
        log.error("Alembic environment not initialized. Run 'database init' first.")
        raise click.UsageError(
            "Alembic not initialized. Run 'cli database init' to initialize."
        )

    cfg = get_alembic_config(logger=log)

    # Load models if --models provided, otherwise let push_schema handle it
    target_metadata = None
    if models_path:
        try:
            load_models(models_path, logger=log)
            # After loading, get metadata from SQLModel
            from sqlmodel import SQLModel

            target_metadata = SQLModel.metadata
        except ValueError as e:
            log.error(str(e))
            raise click.UsageError(str(e))

    success = push_schema(
        force_reset=force_reset,
        accept_data_loss=accept_data_loss,
        create_db=create_db,
        cfg=cfg,
        logger=log,
        target_metadata=target_metadata,
    )
    if not success:
        raise click.Abort()


@cli.command("execute", help="Run raw SQL directly against the database.")
@click.argument("sql_query", required=False, default=None)
@click.option(
    "-f",
    "--file",
    "sql_file",
    type=click.Path(exists=True, dir_okay=False),
    help="SQL file to execute.",
)
@click.option("-s", "--stdin", "use_stdin", is_flag=True, help="Read SQL from stdin.")
@click.option(
    "-t",
    "--transaction",
    is_flag=True,
    default=True,
    show_default=True,
    help="Wrap execution in a transaction.",
)
@click.pass_context
def execute(
    ctx: click.Context,
    sql_query: str | None,
    sql_file: str | None,
    use_stdin: bool,
    transaction: bool,
):
    """
    Execute raw SQL directly against the database.

    SQL can be provided via:
    - Direct argument: cli database execute "SELECT * FROM users"
    - A file (--file path/to/file.sql)
    - Standard input (--stdin, then pipe or type SQL)

    Examples:
        cli database execute "SELECT * FROM users LIMIT 10"
        cli database execute --file schema.sql
        echo "SELECT 1" | cli database execute --stdin
    """
    import sys
    import asyncio
    from pathlib import Path
    from ..utils.database import (
        get_alembic_config,
        get_database_url,
        create_sync_engine,
        create_async_engine,
        is_async_url,
    )
    from sqlalchemy import text

    log = ctx.obj["logger"]

    # Validate input sources - exactly one must be provided
    sources = [sql_file is not None, use_stdin, sql_query is not None]
    if sum(sources) == 0:
        raise click.UsageError(
            "No SQL source provided. Provide SQL as argument, use --file, or --stdin."
        )
    if sum(sources) > 1:
        raise click.UsageError(
            "Multiple SQL sources provided. Use only one of: argument, --file, or --stdin."
        )

    # Read SQL from the appropriate source
    if sql_file:
        sql = Path(sql_file).read_text()
        log.info("Executing SQL from file: %s", sql_file)
    elif use_stdin:
        if sys.stdin.isatty():
            click.echo("Reading SQL from stdin (Ctrl+D to end):")
        sql = sys.stdin.read()
        log.info("Executing SQL from stdin")
    else:
        sql = sql_query

    if not sql or not sql.strip():
        raise click.UsageError("Empty SQL provided.")

    # Get database configuration
    cfg = get_alembic_config(logger=log)
    url = get_database_url(cfg)
    is_async = is_async_url(url)

    def execute_sql(connection, sql_text: str, use_transaction: bool):
        """Execute SQL and return results."""
        statements = [s.strip() for s in sql_text.split(";") if s.strip()]
        total_rows_affected = 0
        results = []

        for stmt in statements:
            result = connection.execute(text(stmt))

            # Check if this is a SELECT-like query that returns rows
            if result.returns_rows:
                rows = result.fetchall()
                columns = result.keys()
                results.append(
                    {
                        "columns": list(columns),
                        "rows": [dict(zip(columns, row)) for row in rows],
                        "statement": stmt[:50] + "..." if len(stmt) > 50 else stmt,
                    }
                )
            else:
                total_rows_affected += result.rowcount if result.rowcount >= 0 else 0

        return results, total_rows_affected

    def format_results(results: list, rows_affected: int):
        """Format and print query results using Rich tables."""
        from rich.table import Table
        from ..utils.logging import console

        for result in results:
            columns = result["columns"]
            rows = result["rows"]

            if not columns:
                continue

            table = Table(show_header=True, header_style="bold cyan")

            # Add columns
            for col in columns:
                table.add_column(col)

            # Add rows (limit to 100)
            for row in rows[:100]:
                table.add_row(*[str(row.get(col, "")) for col in columns])

            console.print(table)

            if len(rows) > 100:
                console.print(f"[dim]... and {len(rows) - 100} more rows[/dim]")

            console.print(
                f"[green]({len(rows)} row{'s' if len(rows) != 1 else ''})[/green]"
            )
            console.print()

        if rows_affected > 0:
            console.print(f"[yellow]Rows affected: {rows_affected}[/yellow]")

    try:
        if is_async:

            async def async_execute():
                engine = create_async_engine(url)
                try:
                    if transaction:
                        async with engine.begin() as connection:
                            results, rows_affected = await connection.run_sync(
                                lambda conn: execute_sql(conn, sql, transaction)
                            )
                    else:
                        async with engine.connect() as connection:
                            results, rows_affected = await connection.run_sync(
                                lambda conn: execute_sql(conn, sql, transaction)
                            )
                            await connection.commit()
                    return results, rows_affected
                finally:
                    await engine.dispose()

            results, rows_affected = asyncio.run(async_execute())
        else:
            engine = create_sync_engine(url)
            try:
                if transaction:
                    with engine.begin() as connection:
                        results, rows_affected = execute_sql(
                            connection, sql, transaction
                        )
                else:
                    with engine.connect() as connection:
                        results, rows_affected = execute_sql(
                            connection, sql, transaction
                        )
                        connection.commit()
            finally:
                engine.dispose()

        format_results(results, rows_affected)
        log.info("✓ SQL executed successfully")

    except Exception as e:
        log.error("✗ SQL execution failed: %s", e)
        raise click.Abort()


@cli.command("seed", help="Run JSON-based database seeder.")
@click.option(
    "--dry-run", is_flag=True, help="Validate and show seeding plan without writing."
)
@click.option(
    "--seeds-dir",
    default="seeds",
    show_default=True,
    help="Directory containing seed JSON files.",
)
@click.option(
    "-e",
    "--env",
    default=None,
    help="Environment to seed (e.g., development). Seeds base files only if not specified.",
)
@click.option(
    "-m",
    "--models",
    "models_path",
    default=None,
    help="Models module path (e.g., app.models). Auto-discovers if not specified.",
)
@click.option(
    "--update",
    "update_existing",
    is_flag=True,
    help="Update existing records instead of skipping them.",
)
@click.option(
    "-r",
    "--reset",
    is_flag=True,
    help="Drop all database contents before seeding.",
)
@click.option(
    "-f",
    "--force",
    is_flag=True,
    help="Skip confirmation prompt for --reset.",
)
@click.pass_context
def seed(
    ctx: click.Context,
    dry_run: bool,
    seeds_dir: str,
    env: str | None,
    models_path: str | None,
    update_existing: bool,
    reset: bool,
    force: bool,
):
    import asyncio
    from .seeder import Seeder, SeederError
    from ..utils.database import (
        get_alembic_config,
        get_database_url,
        load_models,
        create_async_engine,
        create_sync_engine,
        truncate_all_tables,
        is_async_url,
    )
    from ..utils.logging import status_step

    log = ctx.obj["logger"]

    try:
        cfg = get_alembic_config(logger=log)
        database_url = get_database_url(cfg)
    except ValueError as e:
        log.error(str(e))
        raise click.UsageError(str(e))

    # Handle reset flag
    if reset and not dry_run:
        if not force:
            if not confirm(
                "This will truncate all tables before seeding. Are you sure?",
                default=False,
            ):
                log.info("Reset cancelled by user")
                raise click.Abort()

        is_async = is_async_url(database_url)
        with status_step(
            "Truncating all tables",
            success="All tables truncated",
            fail="Failed to truncate tables",
        ):
            if is_async:

                async def async_reset():
                    engine = create_async_engine(database_url)
                    async with engine.begin() as connection:
                        await connection.run_sync(truncate_all_tables)
                    await engine.dispose()

                asyncio.run(async_reset())
            else:
                engine = create_sync_engine(database_url)
                with engine.begin() as connection:
                    truncate_all_tables(connection)
                engine.dispose()

    # Load models
    try:
        model_registry = load_models(models_path, logger=log)
    except ValueError as e:
        log.error(str(e))
        raise click.UsageError(str(e))

    async def run_seeder():
        seeder = Seeder(
            database_url=database_url,
            seeds_dir=seeds_dir,
            model_registry=model_registry,
            environment=env,
            dry_run=dry_run,
            update_existing=update_existing,
            logger=log,
        )
        try:
            await seeder.initialize()
            stats = await seeder.seed_database()
            # `stats.errors` collects failures that do NOT raise — most importantly an
            # unknown `model` name, which makes `_seed_file` return early after skipping
            # every entity in that file. Without this check the command exits 0 and
            # reports success while a whole file silently did nothing.
            if stats.errors:
                for err in stats.errors:
                    log.error("Seeding error: %s", err)
                raise SeederError(
                    f"{len(stats.errors)} seeding error(s); see the log above"
                )
            if not dry_run and stats.files_processed > 0:
                log.info(
                    "Seeding complete: %d files, %d created, %d updated, %d skipped",
                    stats.files_processed,
                    stats.entities_created,
                    stats.entities_updated,
                    stats.entities_skipped,
                )
        finally:
            await seeder.dispose()

    try:
        asyncio.run(run_seeder())
    except SeederError as e:
        log.error("Seeding failed: %s", e)
        raise click.Abort()


@cli.command("test", help="Test database connection and display connection details.")
@click.pass_context
def test_connection(ctx: click.Context):
    """
    Test the database connection and show connection details.

    Verifies that the CLI can connect to the configured database and
    displays diagnostic information including:
    - Database URL (with password masked)
    - Driver type (sync/async)
    - Host and port
    - Database name
    - Connection status
    """
    import asyncio
    from ..utils.database import (
        get_alembic_config,
        get_database_url,
        create_sync_engine,
        create_async_engine,
        is_async_url,
    )
    from sqlalchemy import text
    from sqlalchemy.engine import make_url
    from ..utils.logging import console, status_step

    log = ctx.obj["logger"]

    # Get database configuration
    try:
        cfg = get_alembic_config(logger=log)
        url = get_database_url(cfg)
    except ValueError as e:
        log.error("Failed to get database configuration: %s", e)
        raise click.Abort()

    # Parse URL using SQLAlchemy's make_url
    parsed_url = make_url(url)
    # Create masked URL for display (hide password)
    masked_url = parsed_url.render_as_string(hide_password=True)

    is_async = is_async_url(url)

    # Build connection details for display
    details = [
        f"[bold]URL:[/bold]      {masked_url}",
        f"[bold]Driver:[/bold]   {'[cyan]async[/cyan]' if is_async else '[green]sync[/green]'}",
        f"[bold]Scheme:[/bold]   {parsed_url.drivername}",
    ]
    if parsed_url.host:
        details.append(f"[bold]Host:[/bold]     {parsed_url.host}")
    if parsed_url.port:
        details.append(f"[bold]Port:[/bold]     {parsed_url.port}")
    if parsed_url.database:
        details.append(f"[bold]Database:[/bold] {parsed_url.database}")

    # Display connection details using Rich Panel
    from rich.panel import Panel

    console.print(
        Panel(
            "\n".join(details),
            title="[bold blue]Database Connection Details[/bold blue]",
            border_style="blue",
        )
    )
    console.print()

    # Test connection
    connection_error = None
    try:
        with status_step(
            "Testing database connection...",
            show_success=True,
            success="Connection successful",
        ):
            if is_async:

                async def async_test():
                    engine = create_async_engine(url)
                    try:
                        async with engine.connect() as connection:
                            result = await connection.execute(text("SELECT 1"))
                            result.fetchone()
                        return True
                    finally:
                        await engine.dispose()

                asyncio.run(async_test())
            else:
                engine = create_sync_engine(url)
                try:
                    with engine.connect() as connection:
                        result = connection.execute(text("SELECT 1"))
                        result.fetchone()
                finally:
                    engine.dispose()

        log.info("✓ Database connection test passed")

    except Exception as e:
        connection_error = e

    if connection_error:
        console.print(f"[red]Error:[/red] {connection_error}")
        raise click.Abort()
