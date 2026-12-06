"""
File-system router with Next.js App Router conventions.

The folder tree under ``base_path`` is the URL map. Only ``route.py`` is
special; every other file is ignored, so helpers can live next to the routes
that use them.

    routes/
      (system)/health/route.py    -> /health          (group: not in the URL)
      users/route.py              -> /users
      users/[user_id]/route.py    -> /users/{user_id}
      files/[...path]/route.py    -> /files/{path:path}
      _shared/helpers.py          private: never routed

Folder names:
    ``name``        static segment
    ``[param]``     dynamic segment, ``{param}``
    ``[...param]``  catch-all segment, ``{param:path}``
    ``(group)``     groups folders without adding a segment
    ``_name``       private folder, skipped with everything inside it

``route.py`` declares handlers in any mix of three ways:
    async def get(...), post, put, patch, delete, head, options
    @get(...) / @post(...) / ... on module functions (path defaults to "")
    router = SomeAppRouter()  (an AppRouter or APIRouter, prefix optional)

A handler named ``get`` shadows the ``get`` decorator in that file; if a file
needs both, use ``from app.core import routing`` and ``@routing.get(...)``.

``route.py`` may also set ``tags``, ``dependencies``, ``responses``,
``deprecated`` and ``include_in_schema`` for all of its handlers. Use
``dependencies`` for per-route guards (auth, rate limits); app-wide
middleware belongs in ``create_app``.

Routes are ordered static before dynamic before catch-all, so ``users/me``
wins over ``users/[user_id]`` regardless of file order. Two handlers for the
same method, path and API version fail at startup, as does any route file
that cannot be imported.

The route folder must be a package (have an ``__init__.py``). Route files are
imported as normal modules, with ``[x]`` and ``(x)`` folders as namespace
packages, so relative imports work:
``from ...features.users.service import UserService``. A catch-all folder's
dots are replaced with ``_`` in its module name (``[...path]`` ->
``[___path]``), since Python reads dots as package separators.
"""

import dataclasses
import importlib
import importlib.machinery
import importlib.util
import inspect
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from types import ModuleType
from typing import Any, Optional

from fastapi import APIRouter, params
from fastapi.routing import APIRoute

from .app import AppRouter, route_options
from .version import VersionedRouter
from ..dto import RouteMetadata
from ...constants import Constants
from ...logging import get_logger

logger = get_logger(__name__)

ROUTE_FILE = "route.py"
HTTP_METHODS = ("get", "post", "put", "patch", "delete", "head", "options")

_DYNAMIC = re.compile(r"^\[(?P<name>[^\[\].]+)\]$")
_CATCH_ALL = re.compile(r"^\[\.\.\.(?P<name>[^\[\].]+)\]$")
_GROUP = re.compile(r"^\((?P<name>[^()]+)\)$")
_PARAM = re.compile(r"\{[^}:]+(?::(?P<convertor>[^}]+))?\}")


class RouteDiscoveryError(RuntimeError):
    """A route file or folder breaks the file-routing conventions."""


class RouteConflictError(RouteDiscoveryError):
    """Two handlers answer the same method, path and API version."""


@dataclass
class RouteFileConfig:
    """Options a ``route.py`` sets for all of its handlers."""

    tags: list[Any] = field(default_factory=list)
    dependencies: list[params.Depends] = field(default_factory=list)
    responses: dict[int | str, dict[str, Any]] = field(default_factory=dict)
    deprecated: Optional[bool] = None
    include_in_schema: Optional[bool] = None

    @classmethod
    def from_module(cls, module: ModuleType) -> "RouteFileConfig":
        return cls(
            tags=list(getattr(module, "tags", None) or []),
            dependencies=list(getattr(module, "dependencies", None) or []),
            responses=dict(getattr(module, "responses", None) or {}),
            deprecated=getattr(module, "deprecated", None),
            include_in_schema=getattr(module, "include_in_schema", None),
        )


def segment_to_path(name: str) -> Optional[str]:
    """URL segment for a folder name; None for a group folder."""
    if _GROUP.match(name):
        return None

    for pattern, template in ((_CATCH_ALL, "{%s:path}"), (_DYNAMIC, "{%s}")):
        match = pattern.match(name)
        if match:
            param = match.group("name")
            if not param.isidentifier():
                raise RouteDiscoveryError(
                    f"Folder '{name}': '{param}' is not a valid parameter name"
                )
            return template % param

    if any(c in name for c in "[]()"):
        raise RouteDiscoveryError(f"Folder '{name}' is not a valid route segment")

    return name


def path_specificity(path: str) -> tuple[int, ...]:
    """Sort key placing static segments before dynamic, dynamic before catch-all."""
    ranks = []
    for segment in filter(None, path.split("/")):
        match = _PARAM.search(segment)
        if match is None:
            ranks.append(0)
        elif match.group("convertor") == "path":
            ranks.append(2)
        else:
            ranks.append(1)
    return tuple(ranks)


def _resolve_base_path(base_path: str, relative_to: Optional[str] = None) -> Path:
    path = Path(base_path)

    if path.is_absolute():
        return path.resolve()

    if relative_to:
        return (Path(relative_to).parent / path).resolve()

    # Relative to the file that constructed the FileRouter.
    caller = inspect.stack()[2].filename
    return (Path(caller).parent / path).resolve()


def _package_name(directory: Path) -> Optional[str]:
    """Dotted name of ``directory`` if it sits inside a regular package."""
    parts = []
    current = directory
    while (current / "__init__.py").exists():
        parts.append(current.name)
        current = current.parent
    return ".".join(reversed(parts)) or None


def _register_package(name: str, directory: Path) -> None:
    """Make ``directory`` importable as package ``name`` (for dotted folder names)."""
    if name in sys.modules:
        return
    spec = importlib.machinery.ModuleSpec(name, None, is_package=True)
    spec.submodule_search_locations = [str(directory)]
    sys.modules[name] = importlib.util.module_from_spec(spec)


@dataclass
class _RouteSpec:
    """One handler, with everything ``add_api_route`` needs."""

    path: str
    endpoint: Any
    options: dict[str, Any]
    source: Path

    @property
    def version(self) -> Optional[str]:
        meta = getattr(self.endpoint, Constants.VERSION_METADATA_ATTR, None)
        return str(meta.version) if meta else None


class FileRouter(VersionedRouter):
    """
    Router whose routes come from a Next.js-style folder tree.

    Usage:
        app.include_router(FileRouter("routes", relative_to=__file__))
    """

    def __init__(
        self,
        base_path: str = "routes",
        *,
        prefix: str = "",
        relative_to: Optional[str] = None,
        **kwargs: Any,
    ) -> None:
        """
        Args:
            base_path: Folder holding the route tree. A relative path resolves
                against ``relative_to`` or, if omitted, the calling file.
            prefix: URL prefix for every discovered route.
            relative_to: A file (usually ``__file__``) to resolve ``base_path`` against.
            **kwargs: Passed to VersionedRouter (``tags``, ``dependencies``, ...).
        """
        super().__init__(prefix=prefix, **kwargs)

        self.base_path = _resolve_base_path(base_path, relative_to)
        if not self.base_path.is_dir():
            raise RouteDiscoveryError(f"Route folder not found: {self.base_path}")

        package = _package_name(self.base_path)
        if package is None:
            raise RouteDiscoveryError(
                f"Route folder must be a package (add __init__.py): {self.base_path}"
            )
        self._package = package

        specs: list[_RouteSpec] = []
        self._discover(self.base_path, "", specs)
        _check_conflicts(specs)

        # Stable sort: static before dynamic before catch-all; otherwise
        # discovery order (folder order, then order within each file).
        for spec in sorted(specs, key=lambda s: path_specificity(s.path)):
            self.add_api_route(spec.path, spec.endpoint, **spec.options)

        logger.info(f"FileRouter registered {len(specs)} routes from {self.base_path}")

    def _discover(self, directory: Path, url: str, specs: list[_RouteSpec]) -> None:
        route_file = directory / ROUTE_FILE
        if route_file.is_file():
            found = self._route_specs(route_file, url)
            if not found:
                logger.warning(f"{route_file} defines no handlers")
            specs.extend(found)

        for child in sorted(p for p in directory.iterdir() if p.is_dir()):
            if child.name.startswith(("_", ".")):
                continue
            segment = segment_to_path(child.name)
            child_url = url if segment is None else f"{url}/{segment}"
            self._discover(child, child_url, specs)

    def _load(self, file_path: Path) -> ModuleType:
        module_name = self._module_name(file_path)

        try:
            return importlib.import_module(module_name)
        except Exception as e:
            raise RouteDiscoveryError(f"Failed to import {file_path}: {e}") from e

    def _module_name(self, file_path: Path) -> str:
        """Dotted module name of a route file, registering any aliased folders."""
        parts = [self._package]
        directory = self.base_path

        for folder in file_path.relative_to(self.base_path).parent.parts:
            directory = directory / folder
            parts.append(folder.replace(".", "_"))
            if "." in folder:
                _register_package(".".join(parts), directory)

        return ".".join((*parts, file_path.stem))

    def _route_specs(self, route_file: Path, url: str) -> list[_RouteSpec]:
        module = self._load(route_file)
        config = RouteFileConfig.from_module(module)
        slug = re.sub(r"\W+", "_", url).strip("_") or "root"
        raw: list[tuple[str, Any, dict[str, Any]]] = []

        # Module-level functions: decorated with @get/@post/..., or named get/post/...
        for name, obj in vars(module).items():
            if not inspect.isfunction(obj) or obj.__module__ != module.__name__:
                continue

            meta = getattr(obj, Constants.ROUTE_METADATA_ATTR, None)
            if isinstance(meta, RouteMetadata):
                options = {
                    f.name: getattr(meta, f.name) for f in dataclasses.fields(meta)
                }
                path = options.pop("path")
            elif name in HTTP_METHODS:
                path = ""
                options = {"methods": [name.upper()], "name": f"{name}_{slug}"}
            else:
                continue
            raw.append((path, obj, options))

        # A `router` variable: an AppRouter or APIRouter, flattened.
        router = getattr(module, "router", None)
        if isinstance(router, AppRouter):
            router = router.http_router
        if isinstance(router, APIRouter):
            for route in router.routes:
                if not isinstance(route, APIRoute):
                    raise RouteDiscoveryError(
                        f"{route_file}: the router holds a {type(route).__name__}; "
                        f"only HTTP routes are supported. To nest routers, use "
                        f"AppRouter.include_router, or a subfolder"
                    )
                raw.append((route.path, route.endpoint, route_options(route)))
        elif router is not None:
            raise RouteDiscoveryError(
                f"{route_file}: 'router' must be an AppRouter or APIRouter, "
                f"got {type(router).__name__}"
            )

        specs = []
        for path, endpoint, options in raw:
            options["tags"] = list(
                dict.fromkeys([*config.tags, *(options.get("tags") or [])])
            )
            options["dependencies"] = [
                *config.dependencies,
                *(options.get("dependencies") or []),
            ]
            options["responses"] = {
                **config.responses,
                **(options.get("responses") or {}),
            }
            options["deprecated"] = options.get("deprecated") or config.deprecated
            if config.include_in_schema is False:
                options["include_in_schema"] = False

            specs.append(
                _RouteSpec(
                    path=(url + path) or "/",
                    endpoint=endpoint,
                    options=options,
                    source=route_file,
                )
            )
        return specs


def _check_conflicts(specs: list[_RouteSpec]) -> None:
    seen: dict[tuple, _RouteSpec] = {}
    conflicts = []

    for spec in specs:
        for method in spec.options.get("methods") or ["GET"]:
            key = (method.upper(), spec.path, spec.version)
            other = seen.setdefault(key, spec)
            if other is not spec:
                version = f" (version {spec.version})" if spec.version else ""
                conflicts.append(
                    f"{key[0]} {spec.path}{version}: {other.source} and {spec.source}"
                )

    if conflicts:
        raise RouteConflictError("Conflicting routes:\n  " + "\n  ".join(conflicts))
