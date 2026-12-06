from typing import Annotated

from fastapi import Depends, Request

from ....core.responses import SuccessAPIResponse
from ....core.routing import AppRouter, get
from ....features.health.responses import UNAVAILABLE_RESPONSE, health_response
from ....features.health.schemas import HealthCheckResponse
from ....features.health.service import HealthService

tags = ["Health"]


class HealthRouter(AppRouter):
    service: Annotated[HealthService, Depends()]

    @get(
        response_model=SuccessAPIResponse[HealthCheckResponse],
        responses=UNAVAILABLE_RESPONSE,
        summary="Health report",
    )
    async def get_health_status(self, request: Request):
        return health_response(await self.service.report(request), "Service is healthy")


router = HealthRouter()
