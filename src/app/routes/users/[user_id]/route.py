# /users/{user_id}
from typing import Annotated
from uuid import UUID

from fastapi import Depends

from ....core.responses import SuccessAPIResponse, success
from ....features.users.schemas import UserRead, UserUpdate
from ....features.users.service import UserService

tags = ["Users"]

Users = Annotated[UserService, Depends()]


async def get(user_id: UUID, service: Users) -> SuccessAPIResponse[UserRead]:
    """Get a user."""
    return success(data=await service.get(user_id))


async def patch(
    user_id: UUID, data: UserUpdate, service: Users
) -> SuccessAPIResponse[UserRead]:
    """Update a user."""
    return success(message="User updated", data=await service.update(user_id, data))


async def delete(user_id: UUID, service: Users) -> SuccessAPIResponse[None]:
    """Delete a user."""
    await service.delete(user_id)
    return success(message="User deleted")
