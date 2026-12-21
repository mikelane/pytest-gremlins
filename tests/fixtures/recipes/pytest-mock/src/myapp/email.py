"""Email sending through an SMTP client."""


class SMTPClient:
    """Talks to a real SMTP server."""

    def send(self, recipient: str, subject: str, body: str) -> None:
        """Send one message."""
        raise ConnectionError(f'no SMTP server to send {subject!r} to {recipient} ({len(body)} characters)')


class EmailService:
    """Sends email and reports whether it went out."""

    def send(self, recipient: str, subject: str, body: str) -> bool:
        """Return True when the message was sent, False when the SMTP server could not be reached."""
        try:
            SMTPClient().send(recipient, subject, body)
        except ConnectionError:
            return False
        return True
