# /users
from http import HTTPStatus
from typing import Annotated

from fastapi import Depends, Query

from ...core.responses import SuccessAPIResponse, created, success
from ...core.routing import post
from ...core.schemas import PaginatedResponse, PaginationParams
from ...features.users.schemas import UserCreate, UserRead
from ...features.users.service import UserService

tags = ["Users"]

Users = Annotated[UserService, Depends()]


async def get(
    service: Users,
    params: Annotated[PaginationParams, Query()],
) -> SuccessAPIResponse[PaginatedResponse[UserRead]]:
    """List users."""
    return success(data=await service.list(params))


# A decorator instead of the method name, to set route options.
@post(
    status_code=HTTPStatus.CREATED,
    response_model=SuccessAPIResponse[UserRead],
    summary="Create user",
)
async def create_user(data: UserCreate, service: Users):
    return created(message="User created", data=await service.create(data))
