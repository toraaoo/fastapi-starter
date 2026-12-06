# /health/live: liveness probe. Checks no dependencies, so a database outage
# does not get the process restarted.
from typing import Annotated

from fastapi import Depends

from .....core.responses import SuccessAPIResponse, success
from .....features.health.schemas import LivenessResponse
from .....features.health.service import HealthService

tags = ["Health"]


async def get(
    service: Annotated[HealthService, Depends()],
) -> SuccessAPIResponse[LivenessResponse]:
    """Liveness probe."""
    return success(message="Service is alive", data=await service.liveness())
