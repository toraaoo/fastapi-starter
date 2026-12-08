"""SMTP mailer on the standard library (``smtplib``), run off the event loop."""

import asyncio
import smtplib
import ssl as ssl_lib
from email.message import EmailMessage
from email.utils import formatdate, make_msgid
from typing import Optional

from ..config import MailSettings
from .base import Mail


class SmtpMailer:
    """Sends each mail over a new SMTP connection.

    ``ssl`` connects with implicit TLS (``SMTP_SSL``, usually port 465);
    otherwise ``starttls`` upgrades a plain connection (usually port 587).
    Logs in when ``username`` is set. Errors from ``smtplib``
    (``SMTPException``, ``OSError``) propagate to the caller.
    """

    def __init__(
        self,
        *,
        host: str,
        port: int = 587,
        username: str = "",
        password: str = "",
        starttls: bool = True,
        ssl: bool = False,
        sender: str,
        timeout: float = 30.0,
    ) -> None:
        self.host = host
        self.port = port
        self.username = username
        self.password = password
        self.starttls = starttls
        self.ssl = ssl
        self.sender = sender
        self.timeout = timeout

    @classmethod
    def from_settings(cls, settings: MailSettings) -> "SmtpMailer":
        return cls(
            host=settings.smtp_host,
            port=settings.smtp_port,
            username=settings.smtp_username,
            password=settings.smtp_password.get_secret_value(),
            starttls=settings.smtp_starttls,
            ssl=settings.smtp_ssl,
            sender=settings.sender,
        )

    def build_message(self, mail: Mail) -> EmailMessage:
        message = EmailMessage()
        message["From"] = self.sender
        message["To"] = mail.to
        message["Subject"] = mail.subject
        message["Date"] = formatdate(localtime=False)
        message["Message-ID"] = make_msgid(domain=self._sender_domain())
        message.set_content(mail.text)
        if mail.html is not None:
            message.add_alternative(mail.html, subtype="html")
        return message

    async def send(self, mail: Mail) -> None:
        message = self.build_message(mail)
        await asyncio.to_thread(self._deliver, message)

    def _deliver(self, message: EmailMessage) -> None:
        context = ssl_lib.create_default_context()
        client: smtplib.SMTP
        if self.ssl:
            client = smtplib.SMTP_SSL(
                self.host, self.port, timeout=self.timeout, context=context
            )
        else:
            client = smtplib.SMTP(self.host, self.port, timeout=self.timeout)
        with client:
            if not self.ssl and self.starttls:
                client.starttls(context=context)
            if self.username:
                client.login(self.username, self.password)
            client.send_message(message)

    def _sender_domain(self) -> Optional[str]:
        _, _, domain = self.sender.rpartition("@")
        return domain.strip("> ") or None


__all__ = ["SmtpMailer"]
