from enum import Enum
from typing import TypeVar, Type, Optional, List, cast, Any, Callable, Sequence, Union
from uuid import UUID

from fastapi.params import Depends
from sqlalchemy import ColumnElement, Executable, func
from sqlalchemy.engine import Result
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession as SAAsyncSession
from sqlalchemy.orm import selectinload, Load
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from .filters import Filter, Q
from .manager import db_manager
from ..base import BaseDBModel
from ..base.app import AppObject
from ..exceptions import DatabaseError, NotFoundError, ConflictError, ValidationError
from ..logging import get_logger
from ..utils import get_current_utc_datetime

T = TypeVar("T", bound=BaseDBModel)

# A field name ("-created_at") or a ready-made clause (Client.name.asc()).
OrderByItem = Union[str, ColumnElement[Any]]

logger = get_logger(__name__)


class Repository[T](AppObject):
    """
    Base class for repositories in the application.

    This class serves as a blueprint for all repository classes,
    ensuring they inherit common functionality and structure.
    """

    def __init__(self, session: AsyncSession, model: Type[T]):
        self._session = session
        self._model = model

    @property
    def session(self) -> AsyncSession:
        """
        Returns the current database session.
        """
        return self._session

    @property
    def model(self) -> Type[T]:
        """
        Returns the model class associated with this repository.
        """
        return self._model

    def _apply_filter(self, query: Any, field_name: str, value: Any) -> Any:
        """
        Applies a filter condition to a query.

        :param query: The SQLAlchemy query object.
        :param field_name: The name of the field to filter on.
        :param value: The filter value (can be a Filter instance or a plain value for equality).
        :return: The query with the filter applied.
        """
        if not hasattr(self.model, field_name):
            raise ValueError(f"Invalid filter attribute: {field_name}")

        field = getattr(self.model, field_name)

        # Convert Enum values to their string representation only for hybrid properties
        # (hybrid properties return string values from CASE expressions, not enum types)
        if isinstance(value, Enum):
            field_type = type(field)
            # Check if this is a hybrid property (class name contains 'hybrid' or 'Proxy')
            if "hybrid" in field_type.__module__ or "Proxy" in field_type.__name__:
                value = value.value

        return query.where(
            value.apply(field) if isinstance(value, Filter) else field == value
        )

    def _apply_filters(self, query: Any, q: Optional[Q] = None, **filters) -> Any:
        """
        Applies multiple filters to a query.

        :param query: The SQLAlchemy query object.
        :param q: A Q object for complex OR/AND conditions.
        :param filters: Filter criteria as keyword arguments.
                     Values can be Filter instances (from filters module) or plain values for equality.
        :return: The query with all filters applied.
        """
        # Apply Q object if provided
        if q is not None:
            if not isinstance(q, Q):
                raise TypeError(f"Expected Q instance, got {type(q)}")
            query = query.where(q.resolve(self.model))

        # Apply keyword filters
        for field_name, value in filters.items():
            query = self._apply_filter(query, field_name, value)

        return query

    def _apply_sorting(
        self, query: Any, order_by: Optional[Sequence[OrderByItem]]
    ) -> Any:
        """
        Applies sorting to a query.

        :param query: The SQLAlchemy query object.
        :param order_by: List of field names to sort by. Prefix with '-' for descending order.
                        Example: ['-created_at', 'name'] sorts by created_at DESC, then name ASC.
                        Non-string items are SQLAlchemy clauses applied as-is
                        (e.g. the output of ``sorting.build_order_by``).
        :return: The query with sorting applied.
        :raises ValidationError: If a field name is not an attribute of the model.
        """
        if order_by is None:
            return query

        for field_spec in order_by:
            if not isinstance(field_spec, str):
                query = query.order_by(field_spec)
                continue

            # Determine sort direction
            if field_spec.startswith("-"):
                field_name = field_spec[1:]
                descending = True
            elif field_spec.startswith("+"):
                field_name = field_spec[1:]
                descending = False
            else:
                field_name = field_spec
                descending = False

            # Validate field exists on model
            if not hasattr(self.model, field_name):
                raise ValidationError(f"Invalid sort field: {field_name}")

            field = getattr(self.model, field_name)
            query = query.order_by(field.desc() if descending else field.asc())

        return query

    def _get_eager_options(
        self, eager: Union[bool, tuple[Load, ...]]
    ) -> tuple[Load, ...]:
        """
        Resolves eager loading options.

        :param eager: If True, returns selectinload options for all relationships.
                     If a tuple of Load options, returns as-is.
                     If False, returns empty tuple (no eager loading).
        :return: Tuple of SQLAlchemy loader options.
        """
        if eager is True:
            # Auto-load all relationships using selectinload
            return tuple(
                selectinload(getattr(self.model, rel.key))
                for rel in self.model.__mapper__.relationships
            )
        elif eager is False:
            return ()
        else:
            return eager

    async def get(
        self,
        id: UUID,
        eager: Union[bool, tuple[Load, ...]] = False,
    ) -> Optional[T]:
        """
        Retrieves an entity by its ID.

        :param id: The UUID of the entity to retrieve.
        :param eager: Controls eager loading of relationships.
                     - False (default): Let model's lazy loading handle it.
                     - True: Eagerly load all relationships using selectinload.
                     - Tuple of Load options: Use specific loader strategies.
                       Example: (selectinload(Order.items), joinedload(Order.client))
        :return: The entity instance if found, else None.
        """

        try:
            query = select(self.model).where(self.model.id == id)
            options = self._get_eager_options(eager)

            if options:
                query = query.options(*options)

            result = await self.session.exec(query)
            return result.first()
        except SQLAlchemyError as e:
            logger.error(
                f"Error retrieving {self.model.__name__} with id {id}: {str(e)}"
            )
            raise DatabaseError(
                f"Error retrieving {self.model.__name__} with id {id}"
            ) from e

    async def get_or_raise(
        self,
        id: UUID,
        eager: Union[bool, tuple[Load, ...]] = False,
    ) -> T:
        """
        Retrieves an entity by its ID or raises an error if not found.

        :param id: The UUID of the entity to retrieve.
        :param eager: Controls eager loading of relationships.
                     - False (default): Let model's lazy loading handle it.
                     - True: Eagerly load all relationships using selectinload.
                     - Tuple of Load options: Use specific loader strategies.
        :return: The entity instance.
        :raises NotFoundError: If the entity is not found.
        """

        entity = await self.get(id, eager=eager)

        if entity is None:
            raise NotFoundError(f"{self.model.__name__} with id {id} not found")

        return entity

    async def get_first(
        self,
        q: Optional[Q] = None,
        eager: Union[bool, tuple[Load, ...]] = False,
        **filters,
    ) -> Optional[T]:
        """
        Retrieves the first entity matching the provided filters.

        :param q: A Q object for complex OR/AND conditions.
                 Example:
                     from authentication.core.base.filters import Q, gt, ilike
                     await repo.get_first(q=Q(email=ilike("%@example.com")) | Q(username="admin"))
        :param eager: Controls eager loading of relationships.
                     - False (default): Let model's lazy loading handle it.
                     - True: Eagerly load all relationships using selectinload.
                     - Tuple of Load options: Use specific loader strategies.
        :param filters: Additional filtering criteria as keyword arguments.
             Use filter utility functions from authentication.core.base.filters:
             - gt(value): greater than
             - gte(value): greater than or equal
             - lt(value): less than
             - lte(value): less than or equal
             - ne(value): not equal
             - like(pattern): SQL LIKE (case-sensitive)
             - ilike(pattern): case-insensitive LIKE
             - in_array(values): IN clause
             - not_in_array(values): NOT IN clause
             - is_null(): IS NULL
             - is_not_null(): IS NOT NULL
             - plain value: equality (default)

             Example:
                 from authentication.core.base.filters import gt, ilike
                 await repo.get_first(expires_at=gt(datetime.now()), token=ilike("%abc%"))
        :return: The first entity instance or None.
        """

        try:
            query = select(self.model)
            query = self._apply_filters(query, q=q, **filters)
            options = self._get_eager_options(eager)

            if options:
                query = query.options(*options)

            result = await self.session.exec(query)
            return cast(Optional[T], result.first())
        except SQLAlchemyError as e:
            logger.error(
                f"Error retrieving first {self.model.__name__} entity: {str(e)}"
            )
            raise DatabaseError(
                f"Error retrieving first {self.model.__name__} entity"
            ) from e

    async def all(
        self,
        q: Optional[Q] = None,
        skip: Optional[int] = None,
        limit: Optional[int] = None,
        order_by: Optional[Sequence[OrderByItem] | OrderByItem] = "-created_at",
        eager: Union[bool, tuple[Load, ...]] = False,
        **filters,
    ) -> List[T]:
        """
        Retrieves all entities, optionally filtered by provided criteria.

        :param q: A Q object for complex OR/AND conditions.
                 Example:
                     from authentication.core.base.filters import Q, gt, ilike
                     # Simple OR
                     await repo.all(q=Q(role="admin") | Q(role="moderator"))

                     # Complex nested conditions
                     await repo.all(
                         q=(Q(role="admin") | Q(role="moderator")) & Q(is_active=True)
                     )

                     # With other filters
                     await repo.all(
                         q=Q(email=ilike("%@example.com")) | Q(username=ilike("admin%")),
                         created_at=gt(datetime.now())
                     )
        :param skip: Number of records to skip for pagination.
        :param limit: Maximum number of records to return.
        :param order_by: Field name(s) to sort by. Can be a string or list of strings.
                        Prefix with '-' for descending order, '+' or no prefix for ascending.
                        Examples:
                            order_by="created_at"          # Sort by created_at ASC
                            order_by="-created_at"         # Sort by created_at DESC
                            order_by=["-created_at", "name"]  # Sort by created_at DESC, then name ASC
                            order_by=[Client.name.asc().nulls_last()]  # A ready-made clause
        :param eager: Controls eager loading of relationships.
                     - False (default): Let model's lazy loading handle it.
                     - True: Eagerly load all relationships using selectinload.
                     - Tuple of Load options: Use specific loader strategies.
                       Example: (selectinload(Order.items), joinedload(Order.client))
        :param filters: Additional filtering criteria as keyword arguments.
                     Use filter utility functions from authentication.core.base.filters:
                     - gt(value): greater than
                     - gte(value): greater than or equal
                     - lt(value): less than
                     - lte(value): less than or equal
                     - ne(value): not equal
                     - like(pattern): SQL LIKE (case-sensitive)
                     - ilike(pattern): case-insensitive LIKE
                     - in_array(values): IN clause
                     - not_in_array(values): NOT IN clause
                     - is_null(): IS NULL
                     - is_not_null(): IS NOT NULL
                     - plain value: equality (default)

                     Example:
                         from authentication.core.base.filters import gt, ilike
                         await repo.all(expires_at=gt(datetime.now()), token=ilike("%abc%"))
        :return: A list of entity instances.
        """

        try:
            query = select(self.model)
            query = self._apply_filters(query, q=q, **filters)
            options = self._get_eager_options(eager)

            if options:
                query = query.options(*options)

            # Apply sorting
            if order_by is not None:
                # Convert a single string or clause to a list
                order_by_list = (
                    order_by if isinstance(order_by, (list, tuple)) else [order_by]
                )
                query = self._apply_sorting(query, order_by_list)

            if skip is not None:
                query = query.offset(skip)

            if limit is not None:
                query = query.limit(limit)

            result = await self.session.exec(query)
            return cast(List[T], result.all())
        except SQLAlchemyError as e:
            logger.error(
                f"Error retrieving all {self.model.__name__} entities: {str(e)}"
            )
            raise DatabaseError(
                f"Error retrieving all {self.model.__name__} entities"
            ) from e

    async def create(self, entity: T) -> T:
        """
        Creates a new entity in the database.

        :param entity: The entity instance to create.
        :return: The created entity instance.
        """

        try:
            self.session.add(entity)
            await self.session.commit()
            await self.session.refresh(entity)
            return entity
        except SQLAlchemyError as e:
            logger.error(f"Error creating {self.model.__name__}: {str(e)}")
            await self.session.rollback()
            raise DatabaseError(f"Error creating {self.model.__name__}") from e

    async def update(self, id: UUID, **updates) -> T:
        """
        Updates an existing entity in the database.

        :param id: The UUID of the entity to update.
        :param updates: The fields to update as keyword arguments.
        :return: The updated entity instance.
        """

        entity = await self.get_or_raise(id)

        for attr, value in updates.items():
            if not hasattr(entity, attr):
                raise ValueError(f"Invalid update attribute: {attr}")

            setattr(entity, attr, value)

        try:
            self.session.add(entity)
            await self.session.commit()
            await self.session.refresh(entity)
            return entity
        except SQLAlchemyError as e:
            logger.error(f"Error updating {self.model.__name__} with id {id}: {str(e)}")
            await self.session.rollback()
            raise DatabaseError(
                f"Error updating {self.model.__name__} with id {id}"
            ) from e

    async def delete(self, id: UUID) -> None:
        """
        Deletes an entity from the database.

        :param id: The UUID of the entity to delete.
        """

        entity = await self.get_or_raise(id)

        try:
            await self.session.delete(entity)
            await self.session.commit()
        except SQLAlchemyError as e:
            logger.error(f"Error deleting {self.model.__name__} with id {id}: {str(e)}")
            await self.session.rollback()
            raise DatabaseError(
                f"Error deleting {self.model.__name__} with id {id}"
            ) from e

    async def soft_delete(self, id: UUID) -> T:
        """
        Soft deletes an entity from the database by setting its 'is_deleted' flag to True.

        :param id: The UUID of the entity to soft delete.
        :return: The soft deleted entity instance.
        """
        entity: BaseDBModel = await self.get_or_raise(id)

        if entity.is_deleted:
            raise ConflictError(
                f"{self.model.__name__} with id {id} is already soft deleted"
            )

        return await self.update(id, deleted_at=get_current_utc_datetime())

    async def restore(self, id: UUID) -> T:
        """
        Restores a soft deleted entity by setting its 'is_deleted' flag to False.

        :param id: The UUID of the entity to restore.
        :return: The restored entity instance.
        """
        entity: BaseDBModel = await self.get_or_raise(id)

        if not entity.is_deleted:
            raise ConflictError(
                f"{self.model.__name__} with id {id} is not soft deleted"
            )

        return await self.update(id, deleted_at=None)

    async def count(self, q: Optional[Q] = None, **filters) -> int:
        """
        Counts the number of entities in the database, optionally filtered by provided criteria.

        :param q: A Q object for complex OR/AND conditions.
        :param filters: Additional filtering criteria as keyword arguments.
                     Use filter utility functions from authentication.core.base.filters.
                     See all() method documentation for available filters.
                     Note: order_by parameter is ignored if passed, as sorting doesn't affect count.
        :return: The count of entity instances.
        """

        try:
            # Remove order_by if present since it doesn't affect count
            filters_without_sorting = {
                k: v for k, v in filters.items() if k != "order_by"
            }
            query = select(func.count()).select_from(self.model)
            query = self._apply_filters(query, q=q, **filters_without_sorting)
            result = await self.session.exec(query)
            return result.one()
        except SQLAlchemyError as e:
            logger.error(f"Error counting {self.model.__name__} entities: {str(e)}")
            raise DatabaseError(f"Error counting {self.model.__name__} entities") from e

    async def ids(
        self, q: Optional[Q] = None, limit: Optional[int] = None, **filters
    ) -> List[UUID]:
        """
        Retrieves only the ids of the entities matching the provided criteria,
        ordered by id — e.g. to resolve the target set of a bulk action.

        :param q: A Q object for complex OR/AND conditions.
        :param limit: Maximum number of ids to return. Drop a QueryParams page
                      ``limit`` before passing ``apply()`` output through.
        :param filters: Filtering criteria as keyword arguments (see all()).
                     ``skip`` and ``order_by`` are ignored.
        :return: The matching ids.
        """

        try:
            filters_only = {
                k: v for k, v in filters.items() if k not in {"skip", "order_by"}
            }
            query = select(self.model.id)
            query = self._apply_filters(query, q=q, **filters_only)
            query = query.order_by(self.model.id)

            if limit is not None:
                query = query.limit(limit)

            result = await self.session.exec(query)
            return list(result.all())
        except SQLAlchemyError as e:
            logger.error(f"Error retrieving {self.model.__name__} ids: {str(e)}")
            raise DatabaseError(f"Error retrieving {self.model.__name__} ids") from e

    async def exists(self, q: Optional[Q] = None, **filters) -> bool:
        """
        Checks if any entity exists in the database matching the provided criteria.

        :param q: A Q object for complex OR/AND conditions.
                 Example:
                     from authentication.core.base.filters import Q, gt, is_not_null
                     # Check if admin OR moderator exists
                     await repo.exists(q=Q(role="admin") | Q(role="moderator"))

                     # Complex conditions
                     await repo.exists(
                         q=(Q(email=ilike("%@admin.com")) | Q(username="superadmin")) & Q(is_active=True)
                     )
        :param filters: Filtering criteria as keyword arguments.
                     Use filter utility functions from authentication.core.base.filters:
                     - gt(value): greater than
                     - gte(value): greater than or equal
                     - lt(value): less than
                     - lte(value): less than or equal
                     - ne(value): not equal
                     - like(pattern): SQL LIKE (case-sensitive)
                     - ilike(pattern): case-insensitive LIKE
                     - in_array(values): IN clause
                     - not_in_array(values): NOT IN clause
                     - is_null(): IS NULL
                     - is_not_null(): IS NOT NULL
                     - plain value: equality (default)

                     Example:
                         from authentication.core.base.filters import gt, is_not_null
                         await repo.exists(expires_at=gt(datetime.now()), ip_address=is_not_null())
        :return: True if at least one entity matches the criteria, else False.
        """

        try:
            query = select(self.model)
            query = self._apply_filters(query, q=q, **filters)
            result = await self.session.exec(query)
            return result.first() is not None
        except SQLAlchemyError as e:
            logger.error(
                f"Error checking existence of {self.model.__name__} entities: {str(e)}"
            )
            raise DatabaseError(
                f"Error checking existence of {self.model.__name__} entities"
            ) from e

    async def refresh(self, entity: T) -> T:
        """
        Refreshes the entity instance with the latest data from the database.

        :param entity: The entity instance to refresh.
        :return: The refreshed entity instance.
        """

        try:
            await self.session.refresh(entity)
            return entity
        except SQLAlchemyError as e:
            logger.error(
                f"Error refreshing {self.model.__name__} entity with id {entity.id}: {str(e)}"
            )
            raise DatabaseError(
                f"Error refreshing {self.model.__name__} entity with id {entity.id}"
            ) from e

    async def execute(self, statement: Executable) -> Result[Any]:
        """
        Executes a raw SQL statement directly on the session.

        :param statement: An executable statement (select, insert, update, delete, etc.).
        :return: The result of the execution.

        Example:
            from sqlmodel import select
            from sqlalchemy.orm import selectinload

            stmt = select(Order).options(selectinload(Order.items)).where(Order.id == order_id)
            result = await repo.execute(stmt)
            order = result.scalars().first()
        """

        try:
            # Not ``session.exec``: it unwraps single-entity SQLModel selects
            # into scalars. SQLAlchemy's own method keeps the ``Result``
            # contract without SQLModel's ``execute`` deprecation warning.
            return await SAAsyncSession.execute(self.session, statement)
        except SQLAlchemyError as e:
            logger.error(f"Error executing statement: {str(e)}")
            raise DatabaseError("Error executing statement") from e

    async def load(
        self,
        id: UUID,
        *options: Load,
    ) -> Optional[T]:
        """
        Retrieves an entity by its ID with eager loading of relationships.

        :param id: The UUID of the entity to retrieve.
        :param options: SQLAlchemy loader options for eager loading relationships.
                       Use selectinload, joinedload, subqueryload, etc.

        :return: The entity instance with loaded relationships, or None if not found.

        Example:
            from sqlalchemy.orm import selectinload, joinedload

            # Load order with its items eagerly loaded
            order = await repo.load(order_id, selectinload(Order.items))

            # Load with multiple relationships
            order = await repo.load(
                order_id,
                selectinload(Order.items),
                joinedload(Order.customer)
            )

            # Nested eager loading
            order = await repo.load(
                order_id,
                selectinload(Order.items).selectinload(Item.product)
            )
        """

        try:
            query = select(self.model).where(self.model.id == id)

            if options:
                query = query.options(*options)

            result = await self.session.exec(query)
            return result.first()
        except SQLAlchemyError as e:
            logger.error(f"Error loading {self.model.__name__} with id {id}: {str(e)}")
            raise DatabaseError(
                f"Error loading {self.model.__name__} with id {id}"
            ) from e


def get_repository(model: Type[T]) -> Callable[[AsyncSession], Repository[T]]:
    """
    Dependency injection function to get a repository instance for a given model.

    :param model: The SQLModel class for which to create the repository.
    :return: An instance of Repository for the specified model.
    """

    def init_repository(
        session: AsyncSession = Depends(db_manager.session_dependency),
    ) -> Repository[T]:
        return Repository[T](session=session, model=model)

    return init_repository
