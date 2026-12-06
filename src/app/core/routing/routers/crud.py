from datetime import datetime
from enum import Enum
from http import HTTPStatus
from typing import (
    Optional,
    List,
    Any,
    Dict,
    Type,
    Union,
    Sequence,
    Callable,
    TypeVar,
    Annotated,
    Awaitable,
    ClassVar,
    Mapping,
)
from urllib.parse import urlencode
from uuid import UUID

from fastapi import params
from fastapi.datastructures import Default
from fastapi.params import Depends
from fastapi.responses import Response
from starlette.routing import BaseRoute
from starlette.types import ASGIApp, Lifespan

from .app import AppRouter
from .version import VersionedRoute
from ..query import merge_q, raw_q
from ...base import BaseDBModel, BaseModel
from ...database import Repository
from ...database.filters import Q, is_null
from ...database.repository import get_repository
from ...database.sorting import SortExpression, build_order_by
from ...exceptions import NotFoundError, ValidationError
from ...responses import (
    AppResponse,
    success,
    SuccessAPIResponse,
    created as created_response,
)
from ...schemas import (
    PaginationParams,
    PaginatedResponse,
    PaginationInfo,
)
from ...utils import get_current_utc_datetime, pluralize
from sqlalchemy import ColumnElement, or_
from sqlalchemy.orm import Load, QueryableAttribute

T = TypeVar("T", bound=BaseDBModel)
Dependencies = Optional[Sequence[params.Depends]]
DictTypeAny = Dict[str, Any]


# TODO: Create a generic CRUD controller that can be used with the router


class QueryParams(PaginationParams):
    """
    Query params applicator for applying pagination, filtering, and sorting to queries.
    Can be used as a FastAPI dependency via Depends(Filters).

    Extends PaginationParams to inherit page and limit fields with proper validation.
    Customize by subclassing and adding additional query parameters:

    Example:
        from pydantic import Field

        class CustomQueryParameters(QueryParams):
            search: str | None = Field(default=None)
            sort_by: str | None = Field(default=None)
            is_active: bool | None = Field(default=None)

            def apply(self):
                params = super().apply()

                # Add custom filtering logic

                if self.search:
                    from app.core.database.filters import Q, ilike
                    params['q'] = Q(name=ilike(f"%{self.search}%"))
                # Add more filters as needed
                return params
    """

    def apply(self) -> Dict[str, Any]:
        """
        Return filter parameters to pass to repository.all().
        Override this method in subclasses to add custom filtering/sorting logic.

        :return: Dict of kwargs to pass to repository.all() (e.g., {'skip': offset, 'limit': limit, 'q': Q(...)})
        """
        return {
            "skip": self.offset,
            "limit": self.limit,
        }


class SortableQueryParams(QueryParams):
    """
    QueryParams with an allowlisted ``sort`` param (``sort=field,-field``).

    Subclasses declare the allowlist as zero-arg expression builders, so a
    lookup subquery is only built when that field is requested:

        class ClientQueryParams(SortableQueryParams):
            SORT_FIELDS = {
                "name": lambda: Client.name,
                "createdAt": lambda: Client.created_at,
            }
            DEFAULT_SORT = "name"
            SORT_RESOURCE = "clients"
            SORT_TIEBREAKER = Client.id

    ``SORT_TIEBREAKER`` is the unique column itself or a zero-arg callable
    returning it (ruff's E731 rejects a class-level ``= lambda``; use
    ``staticmethod(lambda: ...)`` when the column must be resolved lazily).

    ``apply()`` always sets ``order_by`` (the default sort when ``sort`` is
    absent), NULLS LAST on every field and the tiebreaker last. Parse errors
    are ValidationErrors (400) raised from ``apply()``, never from pydantic.
    """

    sort: Optional[str] = None

    SORT_FIELDS: ClassVar[Mapping[str, SortExpression]] = {}
    DEFAULT_SORT: ClassVar[str] = "-createdAt"
    SORT_RESOURCE: ClassVar[str] = "items"
    SORT_TIEBREAKER: ClassVar[Union[QueryableAttribute, Callable[[], Any]]]

    def order_by(self) -> List[ColumnElement]:
        # Read off the class: a function stored on the class would bind as a
        # method when read through the instance.
        cls = type(self)
        tiebreaker = cls.SORT_TIEBREAKER
        if not isinstance(tiebreaker, (QueryableAttribute, ColumnElement)):
            tiebreaker = tiebreaker()
        return build_order_by(
            self.sort,
            cls.SORT_FIELDS,
            default=cls.DEFAULT_SORT,
            tiebreaker=tiebreaker,
            resource=cls.SORT_RESOURCE,
        )

    def apply(self) -> Dict[str, Any]:
        params = super().apply()
        params["order_by"] = self.order_by()
        return params


class AppCRUDRouter[T](AppRouter):
    def __init__(
        self,
        *,
        prefix: str = "",
        tags: Optional[List[Union[str, Enum]]] = None,
        dependencies: Optional[Sequence[params.Depends]] = None,
        default_response_class: Type[Response] = Default(AppResponse),
        responses: Optional[Dict[Union[int, str], DictTypeAny]] = None,
        callbacks: Optional[List[BaseRoute]] = None,
        routes: Optional[List[BaseRoute]] = None,
        redirect_slashes: bool = True,
        default: Optional[ASGIApp] = None,
        dependency_overrides_provider: Optional[Any] = None,
        route_class: Type[VersionedRoute] = VersionedRoute,
        on_startup: Optional[Sequence[Callable[[], Any]]] = None,
        on_shutdown: Optional[Sequence[Callable[[], Any]]] = None,
        lifespan: Optional[Lifespan[Any]] = None,
        deprecated: Optional[bool] = None,
        include_in_schema: bool = True,
        model: Type[T],
        create_schema: Optional[Type[BaseModel]] = None,
        update_schema: Optional[Type[BaseModel]] = None,
        get_all_route: Union[bool, Dependencies] = True,
        get_one_route: Union[bool, Dependencies] = True,
        create_route: Union[bool, Dependencies] = True,
        update_route: Union[bool, Dependencies] = True,
        delete_route: Union[bool, Dependencies] = True,
        soft_delete_route: Union[bool, Dependencies] = True,
        restore_route: Union[bool, Dependencies] = True,
        query_params: Type[QueryParams] = QueryParams,
        transform_response: Optional[
            Callable[[T], Union[DictTypeAny, BaseModel]]
        ] = None,
        transform_get_one_response: Optional[
            Callable[[T], Union[DictTypeAny, BaseModel]]
        ] = None,
        exists_callback: Optional[Callable[..., Awaitable[bool]]] = None,
        get_all_eager: Union[bool, tuple[Load, ...]] = False,
        get_one_eager: Union[bool, tuple[Load, ...]] = False,
        default_order_by: Optional[Union[List[str], str]] = "-created_at",
        response_model: Optional[Type[BaseModel]] = None,
        get_one_response_model: Optional[Type[BaseModel]] = None,
        **kwargs,
    ):
        super().__init__(
            prefix=prefix,
            tags=tags,
            dependencies=dependencies,
            default_response_class=default_response_class,
            responses=responses,
            callbacks=callbacks,
            routes=routes,
            redirect_slashes=redirect_slashes,
            default=default,
            dependency_overrides_provider=dependency_overrides_provider,
            route_class=route_class,
            on_startup=on_startup,
            on_shutdown=on_shutdown,
            lifespan=lifespan,
            deprecated=deprecated,
            include_in_schema=include_in_schema,
            **kwargs,
        )
        self.model = model
        self.model_name = model.__name__.lower()
        self.create_schema = create_schema
        self.update_schema = update_schema
        self.exist_callback = exists_callback
        self.get_all_route = get_all_route
        self.get_one_route = get_one_route
        self.create_route = create_route
        self.update_route = update_route
        self.delete_route = delete_route
        self.soft_delete_route = soft_delete_route
        self.restore_route = restore_route
        self.query_params = query_params
        self.transform_response = transform_response
        self.transform_get_one_response = transform_get_one_response
        self.response_model = response_model if response_model else model
        self.get_one_response_model = (
            get_one_response_model if get_one_response_model else self.response_model
        )
        self.get_all_eager = get_all_eager
        self.get_one_eager = get_one_eager
        self.default_order_by = default_order_by

        if self.create_route is not False and not create_schema:
            raise ValueError(
                "create_schema must be provided if create_route is enabled"
            )

        if self.update_route is not False and not update_schema:
            raise ValueError(
                "update_schema must be provided if update_route is enabled"
            )

        self.add_crud_routes()

    def add_crud_routes(self):
        if self.get_all_route is not False:
            self.http_router.add_api_route(
                "",
                self.get_all,
                methods=["GET"],
                dependencies=self.get_all_route
                if isinstance(self.get_all_route, list)
                else None,
                name=f"get_all_{pluralize(self.model_name)}",
                response_model=SuccessAPIResponse[
                    PaginatedResponse[self.response_model]
                ],
            )

        if self.get_one_route is not False:
            self.http_router.add_api_route(
                "/{id}",
                self.get_one,
                methods=["GET"],
                dependencies=self.get_one_route
                if isinstance(self.get_one_route, list)
                else None,
                name=f"get_{self.model_name}",
                response_model=SuccessAPIResponse[self.get_one_response_model],
            )

        if self.create_route is not False:
            self.http_router.add_api_route(
                "",
                self.create,
                methods=["POST"],
                dependencies=self.create_route
                if isinstance(self.create_route, list)
                else None,
                name=f"create_{self.model_name}",
                response_model=SuccessAPIResponse[self.get_one_response_model],
                status_code=HTTPStatus.CREATED,
            )

        if self.update_route is not False:
            self.http_router.add_api_route(
                "/{id}",
                self.update,
                methods=["PATCH"],
                dependencies=self.update_route
                if isinstance(self.update_route, list)
                else None,
                name=f"update_{self.model_name}",
                response_model=SuccessAPIResponse[self.get_one_response_model],
            )

        if self.soft_delete_route is not False:
            self.http_router.add_api_route(
                "/{id}",
                self.soft_delete,
                methods=["DELETE"],
                dependencies=self.soft_delete_route
                if isinstance(self.soft_delete_route, list)
                else None,
                name=f"soft_delete_{self.model_name}",
                response_model=SuccessAPIResponse[self.get_one_response_model],
            )

        if self.restore_route is not False:
            self.http_router.add_api_route(
                "/{id}/restore",
                self.restore,
                methods=["PATCH"],
                dependencies=self.restore_route
                if isinstance(self.restore_route, list)
                else None,
                name=f"restore_{self.model_name}",
                response_model=SuccessAPIResponse[self.get_one_response_model],
            )

        if self.delete_route is not False:
            self.http_router.add_api_route(
                "/{id}/force",
                self.delete,
                methods=["DELETE"],
                dependencies=self.delete_route
                if isinstance(self.delete_route, list)
                else None,
                name=f"delete_{self.model_name}",
                response_model=SuccessAPIResponse[None],
            )

    async def paginate_list(
        self,
        repository: Repository[T],
        query_params: QueryParams,
        *,
        eager: Union[bool, tuple[Load, ...]] = False,
        transform: Optional[Callable[[T], Union[DictTypeAny, BaseModel]]] = None,
        extra_q: Optional[Q] = None,
        transform_page: Optional[Callable[[List[T]], Awaitable[List[Any]]]] = None,
        message: Optional[str] = None,
        include_deleted_since: Optional[datetime] = None,
    ):
        """Run the standard list flow (filter, page, count, envelope) with a
        per-call eager-load set and item serializer. The generated ``get_all``
        route delegates here with the router-level defaults; overrides (e.g.
        a summary list mode) can call it with a different eager/transform
        without mutating shared router state.

        :param extra_q: A Q AND-ed into the params' q, e.g. the caller's
                        visibility scope.
        :param transform_page: Async serializer for the whole page at once, for
                               batched lookups; takes precedence over transform.
        :param message: Overrides the default success message.
        :param include_deleted_since: Delta sync: also return rows soft-deleted
                                      at or after this time (tombstones, with
                                      ``deletedAt`` set), so the app can drop
                                      them. Older deletions stay hidden.
        """
        # Taken before the query: a row committed while this page is read is
        # either in it or newer than this mark (see PaginationInfo.server_time).
        server_time = (
            get_current_utc_datetime()
            if "updated_since" in type(query_params).model_fields
            else None
        )
        filter_params = merge_q(query_params.apply(), extra_q)
        if "order_by" not in filter_params and self.default_order_by is not None:
            # The id tiebreaker keeps offset paging stable when the default
            # sort key has ties (rows would otherwise skip/repeat across pages).
            default_order_by = (
                [self.default_order_by]
                if isinstance(self.default_order_by, str)
                else list(self.default_order_by)
            )
            if "id" not in default_order_by:
                default_order_by.append("id")
            filter_params["order_by"] = default_order_by
        # Hide soft-deleted rows from list results. DELETE defaults to a
        # soft delete (sets deleted_at), so without this the "deleted" row
        # keeps coming back on the next list fetch. Callers that explicitly
        # filter on deleted_at (e.g. a trash view) override this.
        if "deleted_at" in filter_params:
            pass
        elif include_deleted_since is not None:
            deleted_at = getattr(self.model, "deleted_at")
            merge_q(
                filter_params,
                raw_q(
                    or_(
                        deleted_at.is_(None),
                        deleted_at >= include_deleted_since,
                    )
                ),
            )
        else:
            filter_params["deleted_at"] = is_null()
        items = await repository.all(eager=eager, **filter_params)
        # retrieve total count for pagination, ignoring pagination params
        total = await repository.count(
            **{k: v for k, v in filter_params.items() if k not in {"skip", "limit"}}
        )
        page_count = (total + query_params.limit - 1) // query_params.limit
        has_next = query_params.page < page_count
        has_previous = query_params.page > 1

        prefix = self.http_router.prefix
        base_url = (
            prefix if prefix and prefix != "/" else f"/{pluralize(self.model_name)}"
        )

        # Filter params (camelCase aliases) carried across pages, minus None
        # values. JSON mode renders enums by value and dates/UUIDs as ISO
        # strings, so the link parses back to the same filters; list values
        # repeat their key.
        base_query_params = query_params.model_dump(
            mode="json", exclude={"page", "limit"}, by_alias=True, exclude_none=True
        )

        def page_url(page: int) -> str:
            params = {
                **base_query_params,
                "page": str(page),
                "limit": str(query_params.limit),
            }
            return f"{base_url}?{urlencode(params, doseq=True)}"

        next_page_url = page_url(query_params.page + 1) if has_next else None
        previous_page_url = page_url(query_params.page - 1) if has_previous else None

        pagination = PaginationInfo(
            total_items=total,
            total_pages=page_count,
            current_page=query_params.page,
            items_per_page=query_params.limit,
            has_next=has_next,
            has_previous=has_previous,
            next_page_url=next_page_url,
            previous_page_url=previous_page_url,
            server_time=server_time,
        )

        if transform_page:
            items = await transform_page(items)
        elif transform:
            items = [transform(item) for item in items]

        return success(
            message=message
            or f"{pluralize(self.model_name.capitalize())} retrieved successfully",
            data=PaginatedResponse(
                pagination=pagination,
                items=items,
            ),
        )

    @property
    def get_all(self):
        model = self.model
        filters = self.query_params

        async def route(
            repository: Annotated[Repository[T], Depends(get_repository(model))],
            query_params: Annotated[QueryParams, Depends(filters)],
        ):
            return await self.paginate_list(
                repository,
                query_params,
                eager=self.get_all_eager,
                transform=self.transform_response,
            )

        return route

    @property
    def get_one(self):
        model = self.model
        eager = self.get_one_eager

        async def route(
            id: UUID,
            repository: Annotated[Repository[T], Depends(get_repository(model))],
        ):
            item = await repository.get(id, eager=eager)

            if not item:
                raise NotFoundError(message=f"{self.model_name.capitalize()} not found")

            if self.transform_get_one_response:
                item = self.transform_get_one_response(item)
            elif self.transform_response:
                item = self.transform_response(item)

            return success(
                message=f"{self.model_name.capitalize()} retrieved successfully",
                data=item,
            )

        return route

    @property
    def create(self):
        create_schema = self.create_schema
        model = self.model

        async def route(
            data: create_schema,
            repository: Annotated[Repository[T], Depends(get_repository(model))],
        ):
            new_entity = model.model_validate(data)

            exists = False

            if self.exist_callback:
                exists = await self.exist_callback(new_entity, repository)

            if exists:
                raise ValidationError(
                    message=f"{self.model_name.capitalize()} with given details already exists"
                )

            created = await repository.create(new_entity)

            if self.transform_get_one_response:
                created = self.transform_get_one_response(created)
            elif self.transform_response:
                created = self.transform_response(created)

            return created_response(
                message=f"{self.model_name.capitalize()} created successfully",
                data=created,
            )

        return route

    @property
    def update(self):
        update_schema = self.update_schema
        model = self.model

        async def route(
            id: UUID,
            data: update_schema,
            repository: Annotated[Repository[T], Depends(get_repository(model))],
        ):
            exists = await repository.exists(id=id)

            if self.exist_callback:
                # Pass the id being updated so the callback can exclude the
                # record from its own duplicate check; otherwise editing a row
                # without changing its unique field matches itself and wrongly
                # raises "already exists".
                cb_result = await self.exist_callback(data, repository, id)

                if cb_result:
                    raise ValidationError(
                        message=f"{self.model_name.capitalize()} with given details already exists"
                    )

            if not exists:
                raise NotFoundError(message=f"{self.model_name.capitalize()} not found")

            # Only persist fields the client explicitly provided; update schemas
            # created via `make_fields_optional` default every field to None,
            # so a plain model_dump() would overwrite NOT NULL columns with
            # None and trigger 500s on partial updates.
            updated = await repository.update(id, **data.model_dump(exclude_unset=True))

            if self.transform_get_one_response:
                updated = self.transform_get_one_response(updated)
            elif self.transform_response:
                updated = self.transform_response(updated)

            return success(
                message=f"{self.model_name.capitalize()} updated successfully",
                data=updated,
            )

        return route

    @property
    def delete(self):
        model = self.model

        async def route(
            id: UUID,
            repository: Annotated[Repository[T], Depends(get_repository(model))],
        ):
            exists = await repository.exists(id=id)

            if not exists:
                raise NotFoundError(message=f"{self.model_name.capitalize()} not found")

            await repository.delete(id)

            return success(
                message=f"{self.model_name.capitalize()} deleted successfully",
            )

        return route

    @property
    def soft_delete(self):
        model = self.model
        model_name = self.model_name
        transform_get_one = self.transform_get_one_response
        transform_list = self.transform_response

        async def route(
            id: UUID,
            repository: Annotated[Repository[T], Depends(get_repository(model))],
        ):
            exists: BaseDBModel = await repository.get(id)

            if not exists:
                raise NotFoundError(message=f"{model_name.capitalize()} not found")

            if exists.is_deleted:
                raise ValidationError(
                    message=f"{model_name.capitalize()} is already soft deleted"
                )

            deleted = await repository.soft_delete(id)

            if transform_get_one:
                deleted = transform_get_one(deleted)
            elif transform_list:
                deleted = transform_list(deleted)

            return success(
                message=f"{model_name.capitalize()} soft deleted successfully",
                data=deleted,
            )

        return route

    @property
    def restore(self):
        model = self.model
        model_name = self.model_name
        transform_get_one = self.transform_get_one_response
        transform_list = self.transform_response

        async def route(
            id: UUID,
            repository: Annotated[Repository[T], Depends(get_repository(model))],
        ):
            exists: BaseDBModel = await repository.get(id)

            if not exists:
                raise NotFoundError(message=f"{model_name.capitalize()} not found")

            if not exists.is_deleted:
                raise ValidationError(
                    message=f"{model_name.capitalize()} is not deleted"
                )

            restored = await repository.restore(id)

            if transform_get_one:
                restored = transform_get_one(restored)
            elif transform_list:
                restored = transform_list(restored)

            return success(
                message=f"{model_name.capitalize()} restored successfully",
                data=restored,
            )

        return route
