import logging
import re


class PrivateRequestFilter(logging.Filter):
    """Keep invitation and sign-in secrets out of Django request logs."""

    invite = re.compile(r"(/invitations/)[A-Za-z0-9_-]+/")
    query = re.compile(r"(/(?:device/|accounts/google/login/callback/)\?)[^\s\"]+")

    def filter(self, record):
        message = record.getMessage()
        redacted = self.invite.sub(r"\1[redacted]/", message)
        redacted = self.query.sub(r"\1[redacted]", redacted)
        if redacted != message:
            record.msg = redacted
            record.args = ()
        return True
