"""Development console transport that never prints message contents or secrets."""
from django.core.mail.backends.console import EmailBackend


class RedactedConsoleEmailBackend(EmailBackend):
    def write_message(self, message):
        self.stream.write(
            "Email not delivered: console backend active; message content redacted.\n"
        )
