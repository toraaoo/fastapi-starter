"""Rich-powered logger and progress helpers for CLI commands."""

from __future__ import annotations

import logging
from typing import Iterable, Optional, Union

from rich.console import Console
from rich.logging import RichHandler
from rich.progress import (
    BarColumn,
    Progress,
    SpinnerColumn,
    TaskProgressColumn,
    TextColumn,
    TimeRemainingColumn,
)
from rich.prompt import Confirm

__all__ = [
    "console",
    "get_logger",
    "get_progress",
    "get_status",
    "status_step",
    "confirm",
    "configure_rich_logging",
]

console = Console()


def _to_level(level: Union[int, str]) -> int:
    """Normalize log level names/ints to a logging level."""
    if isinstance(level, int):
        return level

    level_value = logging.getLevelName(str(level).upper())
    if isinstance(level_value, int):
        return level_value

    return logging.INFO


def get_logger(
    name: str | None = None, level: int | str = logging.INFO
) -> logging.Logger:
    """
    Build or return a logger configured with Rich output suitable for CLI use.

    On first call for a given logger name, adds a RichHandler. Subsequent calls
    reuse the same logger/handlers; changing the level updates the logger level.
    """
    logger = logging.getLogger(name)
    logger.setLevel(_to_level(level))

    # Add RichHandler if logger has no handlers
    if not logger.handlers:
        handler = RichHandler(
            console=console,
            rich_tracebacks=True,
            markup=True,
            show_time=False,
            show_level=False,
            show_path=False,
        )
        handler.setFormatter(logging.Formatter("%(message)s"))
        logger.addHandler(handler)
        logger.propagate = False

    return logger


def get_progress(
    *,
    columns: Iterable | None = None,
    transient: bool = True,
    expand: bool = True,
    refresh_per_second: float | None = 12.0,
) -> Progress:
    """
    Return a Progress instance bound to the shared console so logs coexist cleanly.

    The default configuration keeps the console uncluttered by hiding the bar
    once complete (transient=True). Logging via get_logger will not break the
    progress display because both share the same Console.
    """
    default_columns = columns or (
        SpinnerColumn(),
        TextColumn("[progress.description]{task.description}"),
        BarColumn(),
        TaskProgressColumn(),
        TimeRemainingColumn(),
    )

    return Progress(
        *default_columns,
        console=console,
        transient=transient,
        expand=expand,
        refresh_per_second=refresh_per_second,
    )


def get_status(
    message: str,
    *,
    spinner: str = "dots",
):
    """
    Thin wrapper around Console.status that shares the Rich console.

    Useful for long-running steps where you want a single-line spinner instead
    of many progress updates that clutter output. Stop the returned Status
    object when done.
    """
    return console.status(message, spinner=spinner, spinner_style="info")


class _StatusStep:
    """
    Context manager that keeps a spinner alive, then prints a final line on exit.

    - Shows spinner while work is running.
    - Clears the spinner on success (no extra line, keeps output tidy).
    - Prints error line on exception (and re-raises).
    """

    def __init__(
        self,
        message: str,
        *,
        success: Optional[str] = None,
        fail: Optional[str] = None,
        spinner: str = "dots",
        show_success: bool = False,
    ):
        self.message = message
        self.success = success or message
        self.fail = fail or message
        self.spinner = spinner
        self.show_success = show_success
        self._status = None

    def __enter__(self):
        self._status = console.status(
            self.message, spinner=self.spinner, spinner_style="info"
        )
        self._status.__enter__()
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        # stop the spinner first
        if self._status:
            self._status.__exit__(exc_type, exc_value, traceback)

        if exc_type is not None:
            console.print(f"[red]ERROR[/red] {self.fail}")
        elif self.show_success:
            console.print(f"[green]OK[/green] {self.success}")

        # propagate exceptions
        return False


def status_step(
    message: str,
    *,
    success: Optional[str] = None,
    fail: Optional[str] = None,
    spinner: str = "dots",
    show_success: bool = False,
) -> _StatusStep:
    """
    Status helper inspired by npm/yarn output.

    Keeps the spinner active while work runs. On success, the spinner line is
    cleared (cursor reset) and a success line is printed (default). On error,
    an error line is printed and retained.
    """
    return _StatusStep(
        message,
        success=success,
        fail=fail,
        spinner=spinner,
        show_success=show_success,
    )


def confirm(
    prompt: str,
    *,
    default: bool = False,
) -> bool:
    """
    Prompt user for confirmation using Rich's Confirm.

    Args:
        prompt: The prompt message to display.
        default: Default value if user just presses Enter.

    Returns:
        True if confirmed, False otherwise.
    """
    return Confirm.ask(prompt, default=default, console=console)


def configure_rich_logging(
    logger_name: str | None = None, level: int | str = logging.INFO
) -> None:
    """
    Configure Rich logging for a logger, ensuring it has the correct handler.

    This function clears existing handlers and adds a RichHandler.
    Used to restore CLI logging after Alembic's fileConfig() reconfigures logging.

    Args:
        logger_name: Name of the logger to configure. If None, configures root logger.
        level: Log level to set.
    """
    logger = logging.getLogger(logger_name)
    logger.setLevel(_to_level(level))

    # Clear existing handlers (fileConfig adds StreamHandler)
    logger.handlers.clear()

    # Add a fresh RichHandler
    handler = RichHandler(
        console=console,
        rich_tracebacks=True,
        markup=True,
        show_time=False,
        show_level=False,
        show_path=False,
    )
    handler.setFormatter(logging.Formatter("%(message)s"))
    logger.addHandler(handler)
    logger.propagate = False
