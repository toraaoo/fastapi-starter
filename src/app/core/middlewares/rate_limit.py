from typing import List

from fastapi import FastAPI
from slowapi import Limiter
from slowapi.middleware import SlowAPIMiddleware
from slowapi.util import get_remote_address


def setup_rate_limiting(app: FastAPI, limits: List[str]) -> None:
    """Sets up rate limiting middleware for the FastAPI app."""

    limiter = Limiter(key_func=get_remote_address, default_limits=limits)

    app.state.limiter = limiter
    app.add_middleware(SlowAPIMiddleware)


__all__ = ["setup_rate_limiting"]
