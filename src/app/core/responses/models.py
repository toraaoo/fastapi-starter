from typing import Any, Optional, List, TypeVar, Literal

from pydantic import BaseModel as PydanticBaseModel

from ..base import BaseModel

T = TypeVar("T", bound=PydanticBaseModel)


class ErrorDetail(BaseModel):
    """Error detail model for error responses."""

    type: str
    code: str
    message: str
    details: Optional[Any] = None
    stack_trace: Optional[List[str]] = None


class BaseAPIResponse(BaseModel):
    status: int
    success: bool
    message: str


class SuccessAPIResponse[T](BaseAPIResponse):
    success: Literal[True] = True
    data: T


class FailureAPIResponse(BaseAPIResponse):
    success: Literal[False] = False
    error: Optional[ErrorDetail]
    code: Optional[str] = None
