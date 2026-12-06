import asyncio
import time

import arrow
from fastapi import Request
from sqlalchemy import text

from ...core.base import Service
from ...core.config import settings
from ...core.database import db_manager
from ...core.logging import get_logger
from ...core.routing.utils import VersionRegistry
from .schemas import (
    DependencyCheck,
    HealthCheckResponse,
    HealthChecks,
    HealthStatus,
    LivenessResponse,
    ReadinessResponse,
)

logger = get_logger(__name__)

# Well under the pool timeout, so a probe fails fast instead of hanging.
DB_CHECK_TIMEOUT_SECONDS = 2.0


class HealthService(Service):
    """Liveness, readiness (dependencies) and a full status report."""

    async def liveness(self) -> LivenessResponse:  # noqa
        return LivenessResponse(status=HealthStatus.HEALTHY)

    async def readiness(self) -> ReadinessResponse:
        checks = HealthChecks(database=await self.check_database())
        return ReadinessResponse(status=checks.database.status, checks=checks)

    async def report(self, request: Request) -> HealthCheckResponse:
        readiness = await self.readiness()
        registry = VersionRegistry()
        start_time = request.app.state.start_time

        return HealthCheckResponse(
            status=readiness.status,
            checks=readiness.checks,
            version=settings.app.version,
            environment=settings.environment.value,
            uptime_seconds=int((arrow.utcnow() - start_time).total_seconds()),
            started_at=start_time.isoformat(),
            latest_version=str(registry.latest_version),
            supported_versions=[str(v) for v in registry.all_versions],
        )

    async def check_database(self) -> DependencyCheck:  # noqa
        started = time.perf_counter()
        try:
            async with asyncio.timeout(DB_CHECK_TIMEOUT_SECONDS):
                async with db_manager.engine.connect() as conn:
                    await conn.execute(text("SELECT 1"))
        except Exception as e:
            logger.warning("Health check: database unavailable: %r", e)
            return DependencyCheck(
                status=HealthStatus.UNHEALTHY,
                error=None if settings.is_production else (str(e) or type(e).__name__),
            )

        return DependencyCheck(
            status=HealthStatus.HEALTHY,
            latency_ms=round((time.perf_counter() - started) * 1000, 2),
        )

    async def test(self):
        return HealthCheckResponse(
            status=HealthStatus.HEALTHY,
        )
