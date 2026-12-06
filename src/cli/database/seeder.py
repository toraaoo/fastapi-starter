"""JSON-based database seeder with dependency resolution and reference support.

This module provides a robust seeder system that:
- Parses JSON seed files with metadata for model targeting and unique field handling
- Resolves dependencies between files and entities using topological sorting
- Supports `$ref:key` references to seeded entities
- Supports `$unique:field:value` lookups for existing database records
- Seeds data in the correct dependency order
- Supports environment-specific seed directories
"""

from __future__ import annotations

import json
import logging
import re
from collections import defaultdict, deque
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, get_type_hints, get_origin, get_args
from uuid import UUID

from sqlalchemy import inspect as sa_inspect, select
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    create_async_engine as create_async_eng,
    async_sessionmaker,
)

from ..utils.logging import get_progress, status_step


class SeederError(Exception):
    """Raised when seeding fails."""

    pass


@dataclass
class SeedFile:
    """Represents a parsed seed file."""

    name: str
    path: Path
    model: str
    model_class: type | None
    unique_fields: list[list[str]]
    depends_on: list[str]
    entities: list[dict[str, Any]]


@dataclass
class SeederStats:
    """Statistics for a seeding run."""

    files_processed: int = 0
    entities_created: int = 0
    entities_updated: int = 0
    entities_skipped: int = 0
    errors: list[str] = field(default_factory=list)


class SeedParser:
    """Parses and validates seed files."""

    REF_PATTERN = re.compile(r"^\$ref:(.+)$")
    UNIQUE_PATTERN = re.compile(r"^\$unique:([^:]+):(.+)$")
    HASH_PATTERN = re.compile(r"^\$hash:(.+)$")

    def parse_file(
        self, path: Path, model_registry: dict[str, type] | None = None
    ) -> SeedFile:
        """Parse a single JSON seed file.

        Args:
            path: Path to the JSON file.
            model_registry: Optional registry to resolve model class.

        Returns:
            Parsed SeedFile instance.

        Raises:
            SeederError: If file is invalid or missing required fields.
        """
        try:
            with open(path) as f:
                data = json.load(f)
        except json.JSONDecodeError as e:
            raise SeederError(f"Invalid JSON in {path}: {e}")
        except OSError as e:
            raise SeederError(f"Cannot read {path}: {e}")

        if not isinstance(data, dict):
            raise SeederError(f"{path}: Root must be an object")

        model = data.get("model")
        if not model:
            raise SeederError(f"{path}: Missing required 'model' field")

        unique_fields = data.get("_unique_fields", [])
        if unique_fields and not isinstance(unique_fields, list):
            raise SeederError(f"{path}: '_unique_fields' must be a list")

        # Backwards/ergonomic support:
        # Allow `_unique_fields: ["email"]` and normalize it to `[["email"]]`.
        # Canonical form is always `list[list[str]]`.
        if unique_fields and all(isinstance(v, str) for v in unique_fields):
            unique_fields = [unique_fields]

        if unique_fields:
            if not all(isinstance(combo, list) for combo in unique_fields):
                raise SeederError(
                    f"{path}: '_unique_fields' must be a list of lists (e.g. [[\"email\"]])"
                )
            for combo in unique_fields:
                if not combo or not all(isinstance(field, str) for field in combo):
                    raise SeederError(
                        f"{path}: each '_unique_fields' entry must be a non-empty list of strings"
                    )

        depends_on = data.get("_depends_on", [])
        if depends_on and not isinstance(depends_on, list):
            raise SeederError(f"{path}: '_depends_on' must be a list")

        entities = data.get("entities", [])
        if not isinstance(entities, list):
            raise SeederError(f"{path}: 'entities' must be a list")

        model_class = model_registry.get(model) if model_registry else None

        return SeedFile(
            name=path.stem,
            path=path,
            model=model,
            model_class=model_class,
            unique_fields=unique_fields,
            depends_on=depends_on,
            entities=entities,
        )

    def parse_directory(
        self, directory: Path, model_registry: dict[str, type] | None = None
    ) -> list[SeedFile]:
        """Parse all JSON files in a directory.

        Args:
            directory: Path to directory containing seed files.
            model_registry: Optional registry to resolve model classes.

        Returns:
            List of parsed SeedFile instances.

        Raises:
            SeederError: If directory doesn't exist or contains invalid files.
        """
        if not directory.exists():
            raise SeederError(f"Seed directory not found: {directory}")

        if not directory.is_dir():
            raise SeederError(f"Not a directory: {directory}")

        files = []
        for path in sorted(directory.glob("*.json")):
            files.append(self.parse_file(path, model_registry))

        return files


class DependencyResolver:
    """Resolves file-level and entity-level dependencies."""

    @staticmethod
    def resolve_file_dependencies(seed_files: list[SeedFile]) -> list[SeedFile]:
        """Resolve dependencies and return seed files in correct order.

        Args:
            seed_files: List of seed files to sort.

        Returns:
            Files sorted in dependency order.

        Raises:
            SeederError: If circular dependencies are detected.
        """
        file_name_map = {sf.name: sf for sf in seed_files}
        graph: dict[str, set[str]] = defaultdict(set)

        in_degree: dict[str, int] = {sf.name: 0 for sf in seed_files}

        for seed_file in seed_files:
            file_name = seed_file.name
            for dep in seed_file.depends_on:
                if dep in file_name_map:
                    graph[dep].add(file_name)
                    in_degree[file_name] += 1

        queue = deque([node for node, degree in in_degree.items() if degree == 0])
        result = []
        visited = set()

        while queue:
            node = queue.popleft()
            if node in visited:
                continue
            visited.add(node)

            if node in file_name_map:
                result.append(file_name_map[node])

            for neighbor in graph.get(node, []):
                in_degree[neighbor] -= 1
                if in_degree[neighbor] == 0:
                    queue.append(neighbor)

        if len(visited) < len(in_degree):
            remaining = set(in_degree.keys()) - visited
            raise SeederError(f"Circular dependencies detected: {remaining}")

        return result

    @staticmethod
    def order_entities_within_file(
        entities: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        """Order entities within a file based on their dependencies.

        Args:
            entities: List of entity dictionaries.

        Returns:
            Entities sorted in dependency order.

        Raises:
            SeederError: If circular dependencies are detected.
        """
        entity_keys = {
            e.get("_key"): i for i, e in enumerate(entities) if e.get("_key")
        }
        graph: dict[int, set[int]] = defaultdict(set)
        in_degree = {i: 0 for i in range(len(entities))}

        for i, entity in enumerate(entities):
            deps = entity.get("_depends_on", [])
            if isinstance(deps, str):
                deps = [deps]
            for dep_key in deps:
                if dep_key in entity_keys:
                    dep_idx = entity_keys[dep_key]
                    graph[dep_idx].add(i)
                    in_degree[i] += 1

            for value in entity.values():
                if isinstance(value, str) and value.startswith("$ref:"):
                    ref_key = value[5:]
                    if ref_key in entity_keys:
                        dep_idx = entity_keys[ref_key]
                        if i not in graph[dep_idx]:
                            graph[dep_idx].add(i)
                            in_degree[i] += 1

        queue = deque([i for i in range(len(entities)) if in_degree[i] == 0])
        result = []
        visited = set()

        while queue:
            idx = queue.popleft()
            if idx in visited:
                continue
            visited.add(idx)
            result.append(entities[idx])

            for neighbor in graph.get(idx, []):
                in_degree[neighbor] -= 1
                if in_degree[neighbor] == 0:
                    queue.append(neighbor)

        if len(visited) < len(entities):
            remaining = [
                entities[i].get("_key", f"entity_{i}")
                for i in range(len(entities))
                if i not in visited
            ]
            raise SeederError(
                f"Circular dependencies detected in entities: {remaining}"
            )

        return result


class EnumConverter:
    """Converts string values to Enum types."""

    def __init__(self):
        self._cache: dict[type, dict[str, Any]] = {}

    def convert_enum_value(self, value: Any, model_class: type, field_name: str) -> Any:
        """Convert a string value to Enum if the field expects an Enum.

        Args:
            value: The value to potentially convert.
            model_class: The model class.
            field_name: The field name.

        Returns:
            The converted value (Enum) or original value.
        """
        if not isinstance(value, str):
            return value

        enum_cls = self._get_enum_class(model_class, field_name)
        if enum_cls is None:
            return value

        try:
            return enum_cls(value)
        except ValueError:
            try:
                return enum_cls[value]
            except KeyError:
                return value

    def _get_enum_class(self, model_class: type, field_name: str) -> type | None:
        """Get the Enum class for a field if it exists."""
        cache_key = (model_class, field_name)
        if cache_key in self._cache:
            return self._cache.get(cache_key)

        enum_cls = None

        try:
            mapper = sa_inspect(model_class)
            for column in mapper.columns:
                if column.key == field_name:
                    col_type = getattr(column.type, "enum_class", None)
                    if col_type is not None:
                        enum_cls = col_type
                        break
        except Exception:
            pass

        if enum_cls is None:
            try:
                hints = get_type_hints(model_class)
                if field_name in hints:
                    hint = hints[field_name]
                    origin = getattr(hint, "__origin__", None)
                    if origin is not None:
                        args = getattr(hint, "__args__", ())
                        for arg in args:
                            if isinstance(arg, type) and issubclass(arg, Enum):
                                enum_cls = arg
                                break
                    elif isinstance(hint, type) and issubclass(hint, Enum):
                        enum_cls = hint
            except Exception:
                pass

        self._cache[cache_key] = enum_cls
        return enum_cls

    def convert_entity_enums(
        self, data: dict[str, Any], model_class: type
    ) -> dict[str, Any]:
        """Convert all enum fields in entity data.

        Args:
            data: Entity data dictionary.
            model_class: The model class.

        Returns:
            Data with enum strings converted to Enum instances.
        """
        return {
            key: self.convert_enum_value(value, model_class, key)
            for key, value in data.items()
        }


class DateConverter:
    """Converts string values to date/datetime types."""

    def __init__(self):
        self._cache: dict[tuple[type, str], type] = {}

    def convert_date_value(self, value: Any, model_class: type, field_name: str) -> Any:
        """Convert a string value to date/datetime if the field expects it.

        Args:
            value: The value to potentially convert.
            model_class: The model class.
            field_name: The field name.

        Returns:
            The converted value (date/datetime) or original value.
        """
        if not isinstance(value, str):
            return value

        date_type = self._get_date_type(model_class, field_name)
        if date_type is None:
            return value

        try:
            from datetime import date, datetime

            if date_type == date:
                return date.fromisoformat(value)
            elif date_type == datetime:
                return datetime.fromisoformat(value)
        except (ValueError, TypeError):
            return value

        return value

    def _get_date_type(self, model_class: type, field_name: str) -> type | None:
        """Get the date/datetime type for a field if it exists."""
        cache_key = (model_class, field_name)
        if cache_key in self._cache:
            return self._cache.get(cache_key)

        date_type = None

        try:
            from datetime import date, datetime
            from sqlalchemy import Date, DateTime

            # Check SQLAlchemy column type first
            try:
                mapper = sa_inspect(model_class)
                for column in mapper.columns:
                    if column.key == field_name:
                        col_type = column.type
                        if isinstance(col_type, Date) or (
                            hasattr(col_type, "python_type")
                            and col_type.python_type == date
                        ):
                            date_type = date
                            break
                        elif isinstance(col_type, DateTime) or (
                            hasattr(col_type, "python_type")
                            and col_type.python_type == datetime
                        ):
                            date_type = datetime
                            break
                        # Also check by type name
                        type_name = type(col_type).__name__
                        if "Date" in type_name and "Time" not in type_name:
                            date_type = date
                            break
                        elif "DateTime" in type_name:
                            date_type = datetime
                            break
            except Exception:
                pass

            # If not found, check type hints
            if date_type is None:
                hints = get_type_hints(model_class)
                if field_name in hints:
                    hint = hints[field_name]
                    if hint == date or hint == datetime:
                        date_type = hint
                    else:
                        origin = get_origin(hint)
                        if origin is not None:
                            args = get_args(hint)
                            for arg in args:
                                if arg == date or arg == datetime:
                                    date_type = arg
                                    break
        except Exception:
            pass

        self._cache[cache_key] = date_type
        return date_type

    def convert_entity_dates(
        self, data: dict[str, Any], model_class: type
    ) -> dict[str, Any]:
        """Convert all date/datetime fields in entity data.

        Args:
            data: Entity data dictionary.
            model_class: The model class.

        Returns:
            Data with date strings converted to date/datetime instances.
        """
        return {
            key: self.convert_date_value(value, model_class, key)
            for key, value in data.items()
        }


class PasswordHasher:
    """Handles password hashing for seed data."""

    def __init__(self):
        self._bcrypt = None

    def _get_bcrypt(self):
        """Lazy load bcrypt."""
        if self._bcrypt is None:
            try:
                import bcrypt

                self._bcrypt = bcrypt
            except ImportError:
                raise SeederError(
                    "bcrypt is required for password hashing. "
                    "Install it with: pip install bcrypt"
                )
        return self._bcrypt

    def hash_password(self, password: str) -> str:
        """Hash a password using bcrypt.

        Args:
            password: Plain text password.

        Returns:
            Hashed password string.
        """
        bcrypt = self._get_bcrypt()
        salt = bcrypt.gensalt()
        hashed = bcrypt.hashpw(password.encode("utf-8"), salt)
        return hashed.decode("utf-8")


class DateCalculator:
    """Handles date calculation for seed data expressions like $date:now-7d."""

    DATE_EXPR_PATTERN = re.compile(r"^(now|today)([+-]\d+)?(d|w|M|y)?$")

    def calculate_date(self, expression: str) -> Any:
        """Calculate a date/datetime from an expression.

        Supported expressions:
        - now: current datetime (timezone-aware)
        - now-7d: 7 days ago
        - now+30d: 30 days from now
        - now-2w: 2 weeks ago
        - now-1M: 1 month ago
        - now-1y: 1 year ago
        - today: today's date (date, not datetime)
        - today-7d: 7 days ago (date)

        Args:
            expression: Date expression to parse.

        Returns:
            Calculated date or datetime.

        Raises:
            SeederError: If expression is invalid.
        """
        import arrow

        match = self.DATE_EXPR_PATTERN.match(expression)
        if not match:
            raise SeederError(f"Invalid date expression: $date:{expression}")

        base = match.group(1)
        offset_value = match.group(2)
        unit = match.group(3)

        if base == "now":
            result = arrow.utcnow()
        else:
            result = arrow.utcnow().floor("day")

        if offset_value and unit:
            offset = int(offset_value)
            unit_map = {
                "d": "days",
                "w": "weeks",
                "M": "months",
                "y": "years",
            }
            shift_unit = unit_map.get(unit, "days")
            result = result.shift(**{shift_unit: offset})

        if base == "today":
            return result.date()
        return result.datetime


class ReferenceResolver:
    """Resolves entity references ($ref, $unique, $hash, and $date)."""

    REF_PATTERN = re.compile(r"^\$ref:(.+)$")
    UNIQUE_PATTERN = re.compile(r"^\$unique:([^:]+):(.+)$")
    HASH_PATTERN = re.compile(r"^\$hash:(.+)$")
    DATE_PATTERN = re.compile(r"^\$date:(.+)$")

    def __init__(
        self,
        entity_lookup: dict[str, Any],
        seed_files: list[SeedFile],
        enum_converter: EnumConverter,
        password_hasher: PasswordHasher | None = None,
        date_calculator: DateCalculator | None = None,
    ):
        self.entity_lookup = entity_lookup
        self.seed_files = seed_files
        self.enum_converter = enum_converter
        self.password_hasher = password_hasher or PasswordHasher()
        self.date_calculator = date_calculator or DateCalculator()
        self._model_by_field: dict[str, type] = {}
        # Memo for `$unique:field:value` lookups, keyed by the whole directive string.
        # Without it every occurrence re-queries the database — and the search loop
        # tries each seed file whose model exposes that attribute, so a file with N
        # rows sharing a directive costs N x (models exposing the field) round trips.
        # Resolutions are stable within a run, so caching is safe.
        self._unique_cache: dict[str, UUID | int] = {}

        for sf in seed_files:
            if sf.model_class:
                for col in sa_inspect(sf.model_class).columns:
                    self._model_by_field[col.key] = sf.model_class

    def register_entity(self, key: str, entity: Any) -> None:
        """Register a seeded entity for later reference.

        Args:
            key: The entity's _key value.
            entity: The database entity instance.
        """
        self.entity_lookup[key] = entity

    async def resolve_unique_reference(
        self,
        field_name: str,
        field_value: str,
        model_class: type,
        session: AsyncSession,
    ) -> UUID | int | None:
        """Resolve a unique field reference by querying the database.

        Args:
            field_name: Field to query by.
            field_value: Value to search for.
            model_class: Model class to query.
            session: Database session.

        Returns:
            Entity ID if found, None otherwise.
        """
        converted_value = self.enum_converter.convert_enum_value(
            field_value, model_class, field_name
        )

        stmt = select(model_class).where(
            getattr(model_class, field_name) == converted_value
        )
        result = await session.execute(stmt)
        entity = result.scalar_one_or_none()

        if entity:
            return getattr(entity, "id", None)
        return None

    async def resolve_references(
        self,
        data: dict[str, Any],
        session: AsyncSession,
        file_name: str,
    ) -> dict[str, Any]:
        """Resolve all references in entity data.

        Args:
            data: Entity data dictionary.
            session: Database session for $unique lookups.
            file_name: Source file name for error messages.

        Returns:
            Entity data with references resolved to actual IDs.

        Raises:
            SeederError: If a reference cannot be resolved.
        """
        resolved = {}

        for key, value in data.items():
            if isinstance(value, str):
                ref_match = self.REF_PATTERN.match(value)
                if ref_match:
                    ref_key = ref_match.group(1)
                    if ref_key in self.entity_lookup:
                        entity = self.entity_lookup[ref_key]
                        resolved[key] = getattr(entity, "id", None)
                        continue
                    raise SeederError(
                        f"Reference key not found: $ref:{ref_key} in {file_name}"
                    )

                unique_match = self.UNIQUE_PATTERN.match(value)
                if unique_match:
                    cached = self._unique_cache.get(value)
                    if cached is not None:
                        resolved[key] = cached
                        continue

                    field_name = unique_match.group(1)
                    field_value = unique_match.group(2)

                    entity_id = None
                    for sf in self.seed_files:
                        if sf.model_class and hasattr(sf.model_class, field_name):
                            entity_id = await self.resolve_unique_reference(
                                field_name, field_value, sf.model_class, session
                            )
                            if entity_id:
                                break

                    if entity_id:
                        self._unique_cache[value] = entity_id
                        resolved[key] = entity_id
                        continue

                    raise SeederError(
                        f"Could not resolve unique reference: {value} in {file_name}"
                    )

                hash_match = self.HASH_PATTERN.match(value)
                if hash_match:
                    plain_value = hash_match.group(1)
                    resolved[key] = self.password_hasher.hash_password(plain_value)
                    continue

                date_match = self.DATE_PATTERN.match(value)
                if date_match:
                    date_expr = date_match.group(1)
                    resolved[key] = self.date_calculator.calculate_date(date_expr)
                    continue

            resolved[key] = value

        return resolved


class Seeder:
    """Main seeder orchestrator.

    Coordinates parsing, dependency resolution, and database seeding.
    """

    def __init__(
        self,
        database_url: str,
        seeds_dir: str | Path,
        model_registry: dict[str, type],
        environment: str | None = None,
        dry_run: bool = False,
        update_existing: bool = False,
        logger: logging.Logger | None = None,
    ):
        """Initialize the seeder.

        Args:
            database_url: Database connection URL (must be async driver).
            seeds_dir: Base directory containing seed files.
            model_registry: Mapping of model names to classes.
            environment: Optional environment name for environment-specific seeds.
            dry_run: If True, validate and report without writing to database.
            update_existing: If True, update existing records. If False (default), skip them.
            logger: Logger instance for output.
        """
        self.database_url = database_url
        self.seeds_dir = Path(seeds_dir)
        self.model_registry = model_registry
        self.environment = environment
        self.dry_run = dry_run
        self.update_existing = update_existing
        self.logger = logger or logging.getLogger(__name__)

        self.parser = SeedParser()
        self.enum_converter = EnumConverter()
        self.date_converter = DateConverter()
        self.stats = SeederStats()

        self._engine = None
        self._session_factory = None

    async def initialize(self) -> None:
        """Initialize database connection."""
        self._engine = create_async_eng(self.database_url)
        self._session_factory = async_sessionmaker(
            self._engine,
            class_=AsyncSession,
            expire_on_commit=False,
        )

    async def dispose(self) -> None:
        """Clean up database connections."""
        if self._engine:
            await self._engine.dispose()

    def _load_seed_files(self) -> list[SeedFile]:
        """Load seed files from base and optional environment directories.

        Returns:
            List of all seed files to process.
        """
        all_files: list[SeedFile] = []

        if self.seeds_dir.exists():
            base_files = self.parser.parse_directory(
                self.seeds_dir, self.model_registry
            )
            all_files.extend(base_files)

        if self.environment:
            env_dir = self.seeds_dir / self.environment
            if env_dir.exists():
                env_files = self.parser.parse_directory(env_dir, self.model_registry)
                all_files.extend(env_files)

        return all_files

    async def seed_database(self) -> SeederStats:
        """Execute the full seeding workflow.

        Returns:
            Statistics about the seeding operation.
        """
        with status_step(
            "Loading seed files...",
            success="Seed files loaded",
            fail="Failed to load seed files",
        ):
            all_files = self._load_seed_files()
            if not all_files:
                self.logger.warning("No seed files found")
                return self.stats

            sorted_files = DependencyResolver.resolve_file_dependencies(all_files)

        if self.dry_run:
            self._log_dry_run_plan(sorted_files)
            return self.stats

        entity_lookup: dict[str, Any] = {}
        ref_resolver = ReferenceResolver(
            entity_lookup, sorted_files, self.enum_converter
        )

        with get_progress() as progress:
            task = progress.add_task("Seeding data", total=len(sorted_files))

            for file in sorted_files:
                with status_step(
                    f"Seeding {file.name}...",
                    success=f"Seeded {file.name}",
                    fail=f"Failed to seed {file.name}",
                ):
                    await self._seed_file(file, ref_resolver)
                progress.advance(task)

        return self.stats

    def _log_dry_run_plan(self, files: list[SeedFile]) -> None:
        """Log detailed dry-run information.

        Args:
            files: Sorted list of seed files.
        """
        self.logger.info("")
        self.logger.info("[bold]Dry Run Summary[/bold]")
        self.logger.info("=" * 50)
        self.logger.info("")

        self.logger.info("[bold]Seeding Order:[/bold]")
        for i, file in enumerate(files, 1):
            deps = (
                f" (depends on: {', '.join(file.depends_on)})"
                if file.depends_on
                else ""
            )
            self.logger.info(
                f"  {i}. {file.name} → {file.model} ({len(file.entities)} entities){deps}"
            )

        self.logger.info("")
        self.logger.info("[bold]Entity Details:[/bold]")

        total_entities = 0
        total_refs = 0
        total_unique_refs = 0
        all_keys: list[str] = []
        all_ref_keys: set[str] = set()
        validation_errors: list[str] = []

        for file in files:
            entity_count = len(file.entities)
            total_entities += entity_count

            if file.model_class is None:
                validation_errors.append(f"Unknown model '{file.model}' in {file.name}")

            ref_count = 0
            unique_count = 0
            keys = []

            for entity in file.entities:
                if "_key" in entity:
                    keys.append(entity["_key"])
                    all_keys.append(entity["_key"])
                for value in entity.values():
                    if isinstance(value, str):
                        if value.startswith("$ref:"):
                            ref_count += 1
                            all_ref_keys.add(value[5:])
                        elif value.startswith("$unique:"):
                            unique_count += 1

            total_refs += ref_count
            total_unique_refs += unique_count

            self.logger.info(f"  [cyan]{file.name}[/cyan]:")
            self.logger.info(f"    Model: {file.model}")
            self.logger.info(f"    Entities: {entity_count}")
            if file.unique_fields:
                self.logger.info(f"    Unique fields: {file.unique_fields}")
            if keys:
                display_keys = ", ".join(keys[:5])
                if len(keys) > 5:
                    display_keys += f" (+{len(keys) - 5} more)"
                self.logger.info(f"    Keys defined: {display_keys}")
            if ref_count:
                self.logger.info(f"    $ref: references: {ref_count}")
            if unique_count:
                self.logger.info(f"    $unique: lookups: {unique_count}")

        undefined_refs = all_ref_keys - set(all_keys)
        if undefined_refs:
            for ref in undefined_refs:
                validation_errors.append(f"Undefined reference: $ref:{ref}")

        self.logger.info("")
        self.logger.info("[bold]Totals:[/bold]")
        self.logger.info(f"  Files: {len(files)}")
        self.logger.info(f"  Entities: {total_entities}")
        self.logger.info(f"  Keys defined: {len(all_keys)}")
        self.logger.info(f"  $ref: references: {total_refs}")
        self.logger.info(f"  $unique: lookups: {total_unique_refs}")

        if validation_errors:
            self.logger.info("")
            self.logger.info("[bold red]Validation Errors:[/bold red]")
            for error in validation_errors:
                self.logger.error(f"  ✗ {error}")
        else:
            self.logger.info("")
            self.logger.info("[bold green]✓ Validation passed[/bold green]")

        self.logger.info("")

    async def _seed_file(self, file: SeedFile, ref_resolver: ReferenceResolver) -> None:
        """Seed a single file's entities.

        Args:
            file: Seed file to process.
            ref_resolver: Reference resolver instance.
        """
        if file.model_class is None:
            self.stats.errors.append(f"Unknown model '{file.model}' in {file.name}")
            self.logger.error(f"Unknown model '{file.model}' in {file.name}")
            return

        sorted_entities = DependencyResolver.order_entities_within_file(file.entities)

        async with self._session_factory() as session:
            for i, raw_entity in enumerate(sorted_entities):
                try:
                    entity_key = raw_entity.get("_key")
                    data = {
                        k: v for k, v in raw_entity.items() if not k.startswith("_")
                    }

                    resolved_data = await ref_resolver.resolve_references(
                        data, session, file.name
                    )

                    resolved_data = self.enum_converter.convert_entity_enums(
                        resolved_data, file.model_class
                    )

                    resolved_data = self.date_converter.convert_entity_dates(
                        resolved_data, file.model_class
                    )

                    db_entity = await self._upsert_entity(
                        session, file.model_class, resolved_data, file.unique_fields
                    )

                    if entity_key and db_entity:
                        ref_resolver.register_entity(entity_key, db_entity)

                except Exception as e:
                    error_msg = f"Error seeding {file.name}[{i}]: {e}"
                    self.stats.errors.append(error_msg)
                    raise SeederError(error_msg) from e

            await session.commit()

        self.stats.files_processed += 1

    async def _upsert_entity(
        self,
        session: AsyncSession,
        model_cls: type,
        data: dict[str, Any],
        unique_fields: list[list[str]],
    ) -> Any:
        """Insert or update an entity based on unique fields.

        Args:
            session: Database session.
            model_cls: Model class.
            data: Entity data (already converted).
            unique_fields: Unique field combinations.

        Returns:
            The created or updated entity.
        """
        if not unique_fields:
            entity = model_cls(**data)
            session.add(entity)
            await session.flush()
            self.stats.entities_created += 1
            return entity

        unique_combo = unique_fields[0]

        unique_values = {field: data.get(field) for field in unique_combo}
        if None in unique_values.values():
            entity = model_cls(**data)
            session.add(entity)
            await session.flush()
            self.stats.entities_created += 1
            return entity

        conditions = [
            getattr(model_cls, field) == value for field, value in unique_values.items()
        ]
        stmt = select(model_cls)
        for cond in conditions:
            stmt = stmt.where(cond)

        result = await session.execute(stmt)
        existing = result.scalar_one_or_none()

        if existing:
            if self.update_existing:
                for key, value in data.items():
                    setattr(existing, key, value)
                await session.flush()
                self.stats.entities_updated += 1
                return existing
            else:
                self.stats.entities_skipped += 1
                unique_key = ", ".join(f"{k}={v}" for k, v in unique_values.items())
                self.logger.warning(
                    f"Skipped {model_cls.__name__} (already exists: {unique_key})"
                )
                return existing
        else:
            entity = model_cls(**data)
            session.add(entity)
            await session.flush()
            self.stats.entities_created += 1
            return entity
