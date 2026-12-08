"""Choose the mailer, in code.

``create_app()`` calls ``setup_mail(app)``: SMTP when ``MAIL_SMTP_HOST`` is
set, else ``LogMailer``. Pass ``mailer=`` to swap it (tests, other
providers). Code that sends mail calls ``get_mailer()``.
"""

from typing import Optional

from fastapi import FastAPI

from ..config import settings
from ..logging import get_logger
from .base import Mailer
from .log import LogMailer
from .smtp import SmtpMailer

logger = get_logger(__name__)

_active: dict[str, Optional[Mailer]] = {"mailer": None}


def setup_mail(
    app: Optional[FastAPI] = None, *, mailer: Optional[Mailer] = None
) -> Mailer:
    """Activate ``mailer`` (default from ``settings.mail``) and store it on
    ``app.state.mailer``."""
    if mailer is None:
        if settings.mail.smtp_host:
            mailer = SmtpMailer.from_settings(settings.mail)
        else:
            if settings.is_production:
                logger.warning(
                    "MAIL_SMTP_HOST is not set; mail is only logged, not sent."
                )
            mailer = LogMailer()
    _active["mailer"] = mailer
    if app is not None:
        app.state.mailer = mailer
    return mailer


def get_mailer() -> Mailer:
    """The mailer ``setup_mail`` activated last, else a ``LogMailer``."""
    return _active["mailer"] or LogMailer()


def reset_mail() -> None:
    """Forget the active mailer (tests)."""
    _active["mailer"] = None


__all__ = ["get_mailer", "reset_mail", "setup_mail"]
