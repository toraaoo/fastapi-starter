"""Development mailer: writes each mail to the log instead of sending it."""

from ..logging import get_logger
from .base import Mail

logger = get_logger(__name__)


class LogMailer:
    """Logs the recipient, subject and text body at INFO. Never fails."""

    async def send(self, mail: Mail) -> None:
        logger.info("Mail to %s\nSubject: %s\n\n%s", mail.to, mail.subject, mail.text)


__all__ = ["LogMailer"]
