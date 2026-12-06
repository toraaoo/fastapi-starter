import traceback
from http import HTTPStatus
from typing import Any, Optional, List, overload

from ..config import settings
from .models import T, SuccessAPIResponse, FailureAPIResponse, ErrorDetail


@overload
def success(
    message: str = ...,
    data: None = None,
    status: int = ...,
) -> SuccessAPIResponse[None]: ...


@overload
def success(
    message: str = ...,
    data: T = ...,
    status: int = ...,
) -> SuccessAPIResponse[T]: ...


@overload
def success(
    message: str = ...,
    data: List[T] = ...,
    status: int = ...,
) -> SuccessAPIResponse[List[T]]: ...


def success(
    message: str = "Success",
    data: None | T | List[T] = None,
    status: int = HTTPStatus.OK,
) -> SuccessAPIResponse[None] | SuccessAPIResponse[T] | SuccessAPIResponse[List[T]]:
    """Create a successful response."""
    return SuccessAPIResponse(status=status, success=True, message=message, data=data)


@overload
def created(
    message: str = ...,
    data: None = None,
) -> SuccessAPIResponse[None]: ...


@overload
def created(
    message: str = ...,
    data: T = ...,
) -> SuccessAPIResponse[T]: ...


def created(
    message: str = "Resource created successfully",
    data: None | T = None,
) -> SuccessAPIResponse[None] | SuccessAPIResponse[T]:
    """Create a resource created response."""
    return success(message=message, data=data, status=HTTPStatus.CREATED)


def no_content(
    message: str = "No content",
) -> SuccessAPIResponse[None]:
    """Create a no content response."""
    return success(message=message, data=None, status=HTTPStatus.NO_CONTENT)


def failure(
    status: int,
    message: str = "Request failed",
    code: str = "FAILURE",
    exception: Optional[Exception] = None,
    details: Optional[Any] = None,
    include_stack_trace: bool = False,
) -> "FailureAPIResponse":
    """Create a failure response."""
    error_detail = None

    if exception:
        stack_trace: Optional[List[str]] = None
        if include_stack_trace:
            stack_trace = traceback.format_exception(
                type(exception), exception, exception.__traceback__
            )

        error_detail = ErrorDetail(
            type=type(exception).__name__,
            code=getattr(exception, "code", code),
            message=str(exception),
            details=getattr(exception, "details", details),
            stack_trace=stack_trace,
        )
    elif details:
        # Create error detail even without exception if details provided
        error_detail = ErrorDetail(
            type="ValidationError", code=code, message=message, details=details
        )

    return FailureAPIResponse(
        status=status, success=False, message=message, code=code, error=error_detail
    )


def internal_error(
    message: str = "Internal server error",
    code: str = "INTERNAL_SERVER_ERROR",
    exception: Optional[Exception] = None,
    details: Optional[Any] = None,
) -> FailureAPIResponse:
    """Create an internal server error response."""
    return failure(
        status=HTTPStatus.INTERNAL_SERVER_ERROR,
        message=message,
        code=code,
        exception=exception,
        details=details,
        include_stack_trace=settings.is_development,
    )


def bad_request(
    message: str = "Bad request",
    code: str = "BAD_REQUEST",
    exception: Optional[Exception] = None,
    details: Optional[Any] = None,
) -> FailureAPIResponse:
    """Create a bad request response."""
    return failure(
        status=HTTPStatus.BAD_REQUEST,
        message=message,
        code=code,
        exception=exception,
        details=details,
    )


def unauthorized(
    message: str = "Unauthorized",
    code: str = "UNAUTHORIZED",
    exception: Optional[Exception] = None,
) -> FailureAPIResponse:
    """Create a 401 Unauthorized response."""
    return failure(
        status=HTTPStatus.UNAUTHORIZED, message=message, code=code, exception=exception
    )


def forbidden(
    message: str = "Forbidden",
    code: str = "FORBIDDEN",
    exception: Optional[Exception] = None,
) -> FailureAPIResponse:
    """Create a 403 Forbidden response."""
    return failure(
        status=HTTPStatus.FORBIDDEN, message=message, code=code, exception=exception
    )


def not_found(
    message: str = "Resource not found",
    code: str = "NOT_FOUND",
    exception: Optional[Exception] = None,
) -> FailureAPIResponse:
    """Create a 404 Not Found response."""
    return failure(
        status=HTTPStatus.NOT_FOUND, message=message, code=code, exception=exception
    )


def conflict(
    message: str = "Resource conflict",
    code: str = "CONFLICT",
    exception: Optional[Exception] = None,
) -> FailureAPIResponse:
    """Create a 409 Conflict response."""
    return failure(
        status=HTTPStatus.CONFLICT, message=message, code=code, exception=exception
    )


def too_many_requests(
    message: str = "Too many requests",
    code: str = "RATE_LIMIT_EXCEEDED",
    exception: Optional[Exception] = None,
) -> FailureAPIResponse:
    """Create a 429 Too Many Requests response."""
    return failure(
        status=HTTPStatus.TOO_MANY_REQUESTS,
        message=message,
        code=code,
        exception=exception,
    )
