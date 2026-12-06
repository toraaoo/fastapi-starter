from http import HTTPStatus

from ...core.base import BaseModel
from ...core.responses import AppResponse, FailureAPIResponse, success
from ...core.responses.models import ErrorDetail
from .schemas import HealthStatus

# OpenAPI entry for the 503 a failing check returns.
UNAVAILABLE_RESPONSE = {
    HTTPStatus.SERVICE_UNAVAILABLE: {
        "model": FailureAPIResponse,
        "description": "A dependency check failed",
    }
}


def health_response(result: BaseModel, healthy_message: str):
    """200 with the result, or 503 with the result in ``error.details``.

    The 503 is returned as a Response so it skips the route's success
    ``response_model``.
    """
    if result.status == HealthStatus.HEALTHY:
        return success(message=healthy_message, data=result)

    message = "Service is unhealthy"
    code = "SERVICE_UNAVAILABLE"
    return AppResponse(
        FailureAPIResponse(
            status=HTTPStatus.SERVICE_UNAVAILABLE,
            message=message,
            code=code,
            error=ErrorDetail(
                type="ServiceUnavailable",
                code=code,
                message=message,
                details=result.model_dump(mode="json", by_alias=True),
            ),
        )
    )
