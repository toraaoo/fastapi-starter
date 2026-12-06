"""Every table model in the app, for Alembic and the database CLI.

Models live with their feature (``app/features/<name>/models.py``). Importing
this package imports each of those modules, so a new feature's tables are
picked up without being listed here.
"""

import importlib
import importlib.util
import pkgutil

from sqlmodel import SQLModel

from .. import features
from ..core.audit.models import AuditLog  # noqa: F401  (registers the table)


def _import_feature_models() -> None:
    for feature in pkgutil.iter_modules(features.__path__):
        if not feature.ispkg:
            continue
        name = f"{features.__name__}.{feature.name}.models"
        if importlib.util.find_spec(name) is not None:
            importlib.import_module(name)


_import_feature_models()

metadata = SQLModel.metadata

_models = {
    mapper.class_.__name__: mapper.class_
    for mapper in SQLModel._sa_registry.mappers
    if getattr(mapper.class_, "__table__", None) is not None
}
globals().update(_models)

__all__ = sorted({*_models, "metadata"})
