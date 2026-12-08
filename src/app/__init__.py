from contextlib import asynccontextmanager

import arrow
from fastapi import FastAPI
from starlette.middleware.cors import CORSMiddleware
from starlette.middleware.gzip import GZipMiddleware

from .core import settings
from .core.audit.request import AuditContextMiddleware
from .core.database import db_manager
from .core.exceptions import setup_exception_handlers
from .core.logging import logger
from .core.mail import setup_mail
from .core.middlewares import (
    setup_rate_limiting,
    setup_logging_middleware,
    setup_version_middleware,
)
from .core.responses import AppResponse
from .core.routing import FileRouter


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Startup actions
    logger.info("Starting up the application")
    logger.info(f"Environment: {settings.environment.value}")
    logger.info(f"Debug mode: {'enabled' if settings.debug else 'disabled'}")

    await db_manager.initialize()

    start_time = arrow.utcnow()
    app.state.start_time = start_time

    yield

    logger.info("Shutting down the application")
    await db_manager.dispose()

    # Shutdown actions


def create_app():
    should_add_docs = settings.is_development and settings.enable_api_docs

    app = FastAPI(
        title=settings.app.name,
        description=settings.app.description,
        version=settings.app.version,
        debug=settings.debug,
        default_response_class=AppResponse,
        docs_url=settings.docs_url if should_add_docs else None,
        redoc_url=settings.redoc_url if should_add_docs else None,
        lifespan=lifespan,
    )

    # Compress JSON over ~1 KB. Added before CORS so CORS stays the outer layer.
    app.add_middleware(GZipMiddleware, minimum_size=1024)

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors.allow_origins,
        allow_credentials=settings.cors.allow_credentials,
        allow_methods=settings.cors.allow_methods,
        allow_headers=settings.cors.allow_headers,
    )

    @app.get("/")
    async def root():
        return {"message": f"{settings.app.name} is running"}

    # Outgoing mail (core/mail): SMTP when MAIL_SMTP_HOST is set, else logged.
    # Pass mailer= to swap it.
    setup_mail(app)

    app.include_router(FileRouter("routes", relative_to=__file__))

    # Middlewares
    if settings.rate_limit.enabled:
        setup_rate_limiting(app, limits=settings.rate_limit.requests_limit)

    setup_logging_middleware(app)
    setup_exception_handlers(app)
    setup_version_middleware(app, vendor_prefix=settings.app.slug)

    # Outermost, so the access log and every transaction of the request see
    # who is acting and from where (core/audit).
    app.add_middleware(AuditContextMiddleware)

    return app


__all__ = ["create_app"]
