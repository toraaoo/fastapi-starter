"""Outgoing email behind one small interface.

* ``Mail``: the message (to, subject, text, optional html).
* ``Mailer``: anything with ``async send(mail)``.
* ``LogMailer`` (development) and ``SmtpMailer`` (stdlib ``smtplib``).

``setup_mail(app)`` picks the mailer from ``settings.mail``; senders call
``get_mailer().send(Mail(...))``.
"""

from .base import Mail, Mailer
from .log import LogMailer
from .setup import get_mailer, reset_mail, setup_mail
from .smtp import SmtpMailer

__all__ = [
    "LogMailer",
    "Mail",
    "Mailer",
    "SmtpMailer",
    "get_mailer",
    "reset_mail",
    "setup_mail",
]
