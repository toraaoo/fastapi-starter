import datetime
import uuid
from typing import Literal, Any, Callable, Optional, Type, Set, TypeVar

import arrow
from pydantic import (
    BaseModel as PydanticBaseModel,
    ConfigDict,
    create_model,
    model_validator,
)
from pydantic.alias_generators import to_camel
from pydantic.main import IncEx
from sqlalchemy import Column, DateTime
from sqlmodel import SQLModel, Field

_T = TypeVar("_T", bound="BaseModel")


class BaseModel(PydanticBaseModel):
    model_config = ConfigDict(
        alias_generator=to_camel, populate_by_name=True, extra="ignore"
    )

    def model_dump(
        self,
        *,
        mode: Literal["json", "python"] | str = "python",
        include: IncEx | None = None,
        exclude: IncEx | None = None,
        context: Any | None = None,
        by_alias: bool | None = False,
        exclude_unset: bool = False,
        exclude_defaults: bool = False,
        exclude_none: bool = True,
        exclude_computed_fields: bool = False,
        round_trip: bool = False,
        warnings: bool | Literal["none", "warn", "error"] = True,
        fallback: Callable[[Any], Any] | None = None,
        serialize_as_any: bool = False,
    ) -> dict[str, Any]:
        return super().model_dump(
            mode=mode,
            include=include,
            exclude=exclude,
            context=context,
            by_alias=by_alias,
            exclude_unset=exclude_unset,
            exclude_defaults=exclude_defaults,
            exclude_none=exclude_none,
            exclude_computed_fields=exclude_computed_fields,
            round_trip=round_trip,
            warnings=warnings,
            fallback=fallback,
            serialize_as_any=serialize_as_any,
        )

    def model_dump_json(
        self,
        *,
        indent: int | None = None,
        ensure_ascii: bool = False,
        include: IncEx | None = None,
        exclude: IncEx | None = None,
        context: Any | None = None,
        by_alias: bool | None = True,
        exclude_unset: bool = False,
        exclude_defaults: bool = False,
        exclude_none: bool = True,
        exclude_computed_fields: bool = False,
        round_trip: bool = False,
        warnings: bool | Literal["none", "warn", "error"] = True,
        fallback: Callable[[Any], Any] | None = None,
        serialize_as_any: bool = False,
    ) -> str:
        return super().model_dump_json(
            indent=indent,
            ensure_ascii=ensure_ascii,
            include=include,
            exclude=exclude,
            context=context,
            by_alias=by_alias,
            exclude_unset=exclude_unset,
            exclude_defaults=exclude_defaults,
            exclude_none=exclude_none,
            exclude_computed_fields=exclude_computed_fields,
            round_trip=round_trip,
            warnings=warnings,
            fallback=fallback,
            serialize_as_any=serialize_as_any,
        )

    @classmethod
    def make_fields_optional(
        cls: Type[_T],
        schema_name: Optional[str] = None,
        exclude: Optional[Set[str]] = None,
    ) -> Type[_T]:
        """
        Creates a new Pydantic model class with all fields made optional.

        Args:
            schema_name: Name for the new model class
            exclude: Field names to exclude from the new model

        Returns:
            A new Pydantic model class with all fields optional.

        Raises:
            ValueError: If exclude contains invalid field names
        """
        exclude = exclude or set()

        # Runtime validation for valid field names
        valid_fields = set(cls.model_fields.keys())
        invalid_fields = exclude - valid_fields
        if invalid_fields:
            raise ValueError(
                f"Invalid field names: {invalid_fields}. Valid fields: {valid_fields}"
            )

        optional_fields = {
            field_name: (Optional[field_info.annotation], None)
            for field_name, field_info in cls.model_fields.items()
            if field_name not in exclude
        }

        update_model = create_model(
            schema_name or f"{cls.__name__}Optional",
            __base__=UpdateBaseModel,
            **optional_fields,
        )

        return update_model


class UpdateBaseModel(BaseModel):
    """
    A Pydantic model with all fields optional and a validator to ensure at least one field is provided.
    """

    @model_validator(mode="after")
    def ensure_one_field_provided(self):
        # Use the set of explicitly-provided fields so an explicit null
        # (e.g. clearing a nullable FK) counts as "provided". A model_dump-based
        # check drops None values and would wrongly reject {"field": null}.
        if not self.__pydantic_fields_set__:
            raise ValueError("At least one field must be provided for update")

        return self


class BaseDBModel(SQLModel, BaseModel, table=False):
    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    created_at: datetime.datetime
    updated_at: datetime.datetime
    deleted_at: Optional[datetime.datetime]

    # Workaround on inheriting to add timestamp fields automatically as sqlalchemy does not allow Column being assigned
    # to more than one model class
    def __init_subclass__(cls, **kwargs):
        if cls.__name__ == "BaseDBModel":
            super().__init_subclass__(**kwargs)
            return

        cls.created_at = Field(
            default_factory=lambda: arrow.utcnow().datetime,
            sa_column=Column(DateTime(timezone=True)),
        )
        cls.updated_at = Field(
            default_factory=lambda: arrow.utcnow().datetime,
            sa_column=Column(
                DateTime(timezone=True), onupdate=lambda: arrow.utcnow().datetime
            ),
        )
        cls.deleted_at = Field(default=None, sa_column=Column(DateTime(timezone=True)))

        super().__init_subclass__(**kwargs)

    @property
    def is_deleted(self) -> bool:
        return self.deleted_at is not None
