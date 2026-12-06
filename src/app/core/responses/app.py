from http import HTTPStatus
from typing import Any, Optional, Mapping

from fastapi.responses import JSONResponse
from pydantic import ValidationError
from starlette.background import BackgroundTask

from .models import BaseAPIResponse, SuccessAPIResponse, FailureAPIResponse


class AppResponse(JSONResponse):
    """Custom JSON response for the application."""

    def __init__(
        self,
        content: Any,
        status_code: int = HTTPStatus.OK,
        headers: Optional[Mapping[str, str]] = None,
        media_type: Optional[str] = None,
        background: Optional[BackgroundTask] = None,
    ) -> None:
        """Initialize the response with sanitized content."""
        # If content is already a dict, validate it through Response model
        is_success = status_code < 400
        response_class = SuccessAPIResponse if is_success else FailureAPIResponse

        if isinstance(content, BaseAPIResponse):
            sanitized = content
        else:
            # Wrap raw content in a success response
            try:
                sanitized = response_class.model_validate(content)
            except ValidationError:
                sanitized = response_class(
                    status=status_code,
                    message="Success" if is_success else "Failed",
                    data=content,
                )

        super().__init__(
            content=sanitized.model_dump(exclude_none=True),
            status_code=sanitized.status,
            headers=headers,
            media_type=media_type,
            background=background,
        )
