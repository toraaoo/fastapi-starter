import os
from enum import Enum

from alembic import __path__ as alembic_path


class AlembicTemplate(str, Enum):
    """Available Alembic template types."""

    ASYNC = "async"
    GENERIC = "generic"
    MULTIDB = "multidb"
    PYPROJECT = "pyproject"
    PYPROJECT_ASYNC = "pyproject_async"

    @classmethod
    def get_available_templates(cls) -> list[str]:
        """Dynamically discover available templates from Alembic installation."""
        try:
            templates_dir = os.path.join(alembic_path[0], "templates")
            if os.path.exists(templates_dir):
                return [
                    d
                    for d in os.listdir(templates_dir)
                    if os.path.isdir(os.path.join(templates_dir, d))
                ]
        except (OSError, AttributeError):
            pass
        return [template.value for template in cls]
