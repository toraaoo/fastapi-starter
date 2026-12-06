import importlib
import pkgutil
import sys

import click

from cli.utils.logging import get_logger


def _register_commands(group: click.Group) -> None:
    try:
        commands_pkg = importlib.import_module("cli.commands")
        prefix = f"{commands_pkg.__name__}."

        for module in pkgutil.iter_modules(commands_pkg.__path__, prefix):
            mod = importlib.import_module(module.name)
            command = getattr(mod, "cli", None)
            if isinstance(command, click.Command):
                group.add_command(command)
    except ModuleNotFoundError:
        pass

    try:
        database_pkg = importlib.import_module("cli.database")
        prefix = f"{database_pkg.__name__}."

        for module in pkgutil.iter_modules(database_pkg.__path__, prefix):
            mod = importlib.import_module(module.name)
            command = getattr(mod, "cli", None)
            if isinstance(command, click.Command):
                group.add_command(command)
    except ModuleNotFoundError:
        pass


@click.group(help="Top-level CLI.")
@click.option("--log-level", default="INFO", help="Log level (e.g. INFO, DEBUG).")
@click.pass_context
def cli(ctx: click.Context, log_level: str):
    ctx.ensure_object(dict)
    ctx.obj["logger"] = get_logger("cli", level=log_level)
    _audit_as_cli()


def _audit_as_cli() -> None:
    """Rows the CLI writes through an ORM session (seeds, jobs) are audited as
    source "cli", with the command name; a job that runs on a schedule
    re-labels itself "system". `database execute` runs raw SQL on a plain
    connection, so its writes show as source "db" with the database user."""
    from app.core.audit import SOURCE_CLI, install_session_hook
    from app.core.audit import set_default_audit_context

    # Only command words: arguments (e.g. the SQL of `database execute`) stay out.
    words = []
    for arg in sys.argv[1:]:
        if arg.startswith("-") or " " in arg or len(words) == 3:
            break
        words.append(arg)
    set_default_audit_context(SOURCE_CLI, command=" ".join(words) or None)
    install_session_hook()


_register_commands(cli)


def main() -> None:
    cli()


if __name__ == "__main__":
    main()
