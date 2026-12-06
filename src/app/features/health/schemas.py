from enum import Enum
from typing import List, Optional

from ...core.base import BaseModel


class HealthStatus(str, Enum):
    HEALTHY = "healthy"
    UNHEALTHY = "unhealthy"


class DependencyCheck(BaseModel):
    status: HealthStatus
    latency_ms: Optional[float] = None
    # Left out in production: driver errors can name hosts and users.
    error: Optional[str] = None


class HealthChecks(BaseModel):
    database: DependencyCheck


class LivenessResponse(BaseModel):
    status: HealthStatus


class ReadinessResponse(BaseModel):
    status: HealthStatus
    checks: HealthChecks


class HealthCheckResponse(ReadinessResponse):
    version: str
    environment: str
    uptime_seconds: int
    started_at: str
    latest_version: str
    supported_versions: List[str]
