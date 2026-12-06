import math
from typing import Annotated
from uuid import UUID

from fastapi import Depends

from ...core.base import Service
from ...core.exceptions import ConflictError
from ...core.schemas import PaginatedResponse, PaginationInfo, PaginationParams
from .models import User
from .repository import UserRepository
from .schemas import UserCreate, UserRead, UserUpdate


class UserService(Service):
    def __init__(self, users: Annotated[UserRepository, Depends()]):
        self.users = users

    async def list(self, params: PaginationParams) -> PaginatedResponse[UserRead]:
        total = await self.users.count()
        items = await self.users.all(skip=params.offset, limit=params.limit)
        pages = math.ceil(total / params.limit) if total else 0

        return PaginatedResponse[UserRead](
            items=[self._read(user) for user in items],
            pagination=PaginationInfo(
                total_items=total,
                total_pages=pages,
                current_page=params.page,
                items_per_page=params.limit,
                has_next=params.page < pages,
                has_previous=params.page > 1,
            ),
        )

    async def get(self, user_id: UUID) -> UserRead:
        return self._read(await self.users.get_or_raise(user_id))

    async def create(self, data: UserCreate) -> UserRead:
        if await self.users.get_by_email(data.email):
            raise ConflictError(f"A user with email {data.email} already exists")

        return self._read(await self.users.create(User(**data.model_dump())))

    async def update(self, user_id: UUID, data: UserUpdate) -> UserRead:
        changes = data.model_dump(exclude_unset=True, exclude_none=False)
        email = changes.get("email")
        if email:
            existing = await self.users.get_by_email(email)
            if existing and existing.id != user_id:
                raise ConflictError(f"A user with email {email} already exists")

        return self._read(await self.users.update(user_id, **changes))

    async def delete(self, user_id: UUID) -> None:
        await self.users.delete(user_id)

    @staticmethod
    def _read(user: User) -> UserRead:
        return UserRead.model_validate(user, from_attributes=True)
