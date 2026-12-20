"""Email backends for KoNote."""
import logging

from django.core.mail.backends.base import BaseEmailBackend

logger = logging.getLogger(__name__)


class RedactedConsoleBackend(BaseEmailBackend):
    """Used on live sites when no real email server is set up.

    Django's console backend prints whole emails into the server log,
    including password reset codes and invite links. This backend only
    logs that an email could not be sent and who it was for, never the
    subject or body.
    """

    def send_messages(self, email_messages):
        for message in email_messages:
            logger.warning(
                "Email not sent: no email server is configured (EMAIL_BACKEND). "
                "Recipients: %d.",
                len(message.recipients()),
            )
        return 0
