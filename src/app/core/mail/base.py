"""The message and the sender interface every mailer implements."""

from dataclasses import dataclass
from typing import Optional, Protocol, runtime_checkable


@dataclass(frozen=True)
class Mail:
    """One email to one recipient: plain text, optionally with an HTML part."""

    to: str
    subject: str
    text: str
    html: Optional[str] = None


@runtime_checkable
class Mailer(Protocol):
    """Sends a ``Mail``; raises when delivery fails."""

    async def send(self, mail: Mail) -> None: ...


__all__ = ["Mail", "Mailer"]
