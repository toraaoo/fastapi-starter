from sqlmodel import Field

from ...core.base import BaseDBModel


class User(BaseDBModel, table=True):
    __tablename__ = "users"

    email: str = Field(max_length=320, unique=True, index=True)
    name: str = Field(max_length=255)
    is_active: bool = Field(default=True)
