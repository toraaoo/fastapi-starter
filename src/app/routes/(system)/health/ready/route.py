# /health/ready: readiness probe. 503 while a dependency is down, so traffic
# is held back until it recovers.
from typing import Annotated

from fastapi import Depends

from .....core.responses import SuccessAPIResponse
from .....core.routing import get
from .....features.health.responses import UNAVAILABLE_RESPONSE, health_response
from .....features.health.schemas import ReadinessResponse
from .....features.health.service import HealthService

tags = ["Health"]


@get(
    response_model=SuccessAPIResponse[ReadinessResponse],
    responses=UNAVAILABLE_RESPONSE,
    summary="Readiness probe",
)
async def readiness(service: Annotated[HealthService, Depends()]):
    return health_response(await service.readiness(), "Service is ready")
