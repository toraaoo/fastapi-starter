import os
import re
from logging import Logger

from alembic import command as alembic_command
from alembic.config import Config

from .templates import AlembicTemplate
from ..utils.logging import get_logger


def init_alembic_env(
    *,
    directory: str = "alembic",
    template: AlembicTemplate | str = AlembicTemplate.GENERIC,
    package: bool = False,
    config_file: str = "alembic.ini",
    logger: Logger | None = None,
) -> None:
    """
    Initialize Alembic environment in the given directory.

    Args:
        directory: Target directory for Alembic environment.
        template: Alembic template to use (enum or string).
        package: Write an __init__.py file to the script location.
        config_file: Name of the Alembic config file to create.
        logger: Optional logger instance.
    """
    log = logger or get_logger("cli.database")
    cfg = Config()
    cfg.config_file_name = config_file

    template_str = template.value if isinstance(template, AlembicTemplate) else template
    log.info(
        "Initializing Alembic at %s (template=%s, package=%s)",
        directory,
        template_str,
        package,
    )
    alembic_command.init(cfg, directory, template=template_str, package=package)

    if os.path.exists(config_file):
        with open(config_file, "r") as f:
            lines = f.readlines()

        in_logger_alembic = False
        modified = False

        for i, line in enumerate(lines):
            if line.strip().startswith("[logger_alembic]"):
                in_logger_alembic = True
            elif line.strip().startswith("[") and in_logger_alembic:
                in_logger_alembic = False
            elif in_logger_alembic and re.match(
                r"^\s*level\s*=\s*(INFO|DEBUG|ERROR|WARNING|CRITICAL)", line
            ):
                lines[i] = re.sub(
                    r"^(\s*level\s*=\s*)(INFO|DEBUG|ERROR|WARNING|CRITICAL)",
                    r"\1WARNING",
                    line,
                )
                modified = True

        if modified:
            with open(config_file, "w") as f:
                f.writelines(lines)
