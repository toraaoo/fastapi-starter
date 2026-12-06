import datetime
import uuid

from pydantic import EmailStr, Field

from ...core.base import BaseModel


class UserCreate(BaseModel):
    email: EmailStr
    name: str = Field(min_length=1, max_length=255)


UserUpdate = UserCreate.make_fields_optional("UserUpdate")


class UserRead(BaseModel):
    id: uuid.UUID
    email: str
    name: str
    is_active: bool
    created_at: datetime.datetime
    updated_at: datetime.datetime
