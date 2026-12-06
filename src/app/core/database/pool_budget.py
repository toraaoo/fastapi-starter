"""How many Postgres connections the API can ask for, across its workers.

Every worker process builds its own engine, so each one holds its own pool:
``pool_size`` connections it keeps, plus up to ``max_overflow`` more under
load. Two workers can therefore open twice what one could. Postgres refuses
connections past ``max_connections`` (100 by default), and a
refused connection is a failed request, so the worker count and the pool
settings have to be sized together.
"""

import os

# Postgres keeps ``superuser_reserved_connections`` (3 by default) back for
# superusers. The rest of the headroom is for what connects beside the API:
# migrations and seeds run from the container, psql sessions, backups.
RESERVED_CONNECTIONS = 3
OPERATIONS_HEADROOM = 7


def worker_count() -> int:
    """Worker processes uvicorn starts for this container.

    ``fastapi run`` passes no explicit count, so uvicorn reads
    ``WEB_CONCURRENCY`` (set in the Dockerfile) and falls back to one worker.
    """
    try:
        return max(1, int(os.environ.get("WEB_CONCURRENCY", "1")))
    except ValueError:
        return 1


def max_api_connections(workers: int, pool_size: int, max_overflow: int) -> int:
    """The most connections the API can hold at once, all workers saturated."""
    return max(1, workers) * (pool_size + max(0, max_overflow))


def connection_budget(max_connections: int) -> int:
    """Connections the API may use out of the server's ``max_connections``."""
    return max_connections - RESERVED_CONNECTIONS - OPERATIONS_HEADROOM


def pool_fits(
    workers: int, pool_size: int, max_overflow: int, max_connections: int
) -> bool:
    return max_api_connections(workers, pool_size, max_overflow) <= connection_budget(
        max_connections
    )
