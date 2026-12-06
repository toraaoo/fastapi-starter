import os
from logging import Logger
from typing import Optional

from alembic.config import Config
from alembic.runtime.environment import EnvironmentContext
from alembic.script import ScriptDirectory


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

    return False


def _resolve_script_location(cfg: Config) -> str:
    """Resolve the script location path from config."""
    script_location = cfg.get_main_option("script_location", "alembic")
    config_file = cfg.config_file_name or "alembic.ini"
    config_dir = os.path.dirname(os.path.abspath(config_file))
    return os.path.normpath(script_location.replace("%(here)s", config_dir))


def _load_env_config(cfg: Config) -> None:
    """
    Load configuration from env.py by executing it in a controlled context.
    This allows env.py to dynamically set sqlalchemy.url and other options.

    The env.py is executed using EnvironmentContext and ScriptDirectory,
    which is Alembic's standard mechanism for running the environment script.
    """
    try:
        script = ScriptDirectory.from_config(cfg)

        # Execute env.py in a context that won't run migrations
        # but will allow it to modify the config
        with EnvironmentContext(
            cfg,
            script,
            as_sql=True,  # Prevents actual database operations
        ):
            # This runs env.py, which can modify cfg via context.config
            script.run_env()

    except Exception:
        # If loading fails, silently continue - env.py might not exist
        # or might not be compatible with this loading mechanism
        pass


def get_alembic_config(
    *,
    config_file: str = "alembic.ini",
    script_location: Optional[str] = None,
    logger: Optional[Logger] = None,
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

    # Load env.py first to allow it to set default configuration
    if load_env:
        _load_env_config(cfg)

    # Priority: explicit param > env var > env.py > alembic.ini
    # Explicit parameters override everything, including env.py
    url = database_url or os.environ.get("DATABASE_URL")
    if url:
        cfg.set_main_option("sqlalchemy.url", url)

    if logger:
        cfg.attributes["logger"] = logger

    return cfg
