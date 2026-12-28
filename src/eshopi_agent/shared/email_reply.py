"""Provider-independent configuration and feedback limits for email replies."""

import re

from eshopi_agent.shared.outbound_email import safe_content

REPLY_ENABLED = "ESHOPI_EMAIL_REPLY_ENABLED"
FEEDBACK_COMMENT_LIMIT = 400
FEEDBACK_REASONS = ("factual_issue", "missing_context", "tone_or_wording")

_PRIVATE_COMMENT = re.compile(
    r"(?im)^\s*(?:>|(?:from|to|cc|bcc|subject|date|sent|od|do|temat):)"
    r"|-----BEGIN [A-Z ]*PRIVATE KEY-----|\b(?:password|passcode|otp|api[ _-]?key|"
    r"secret|access token|hasło|klucz)\s*[:=]|\b(?:sk-|gh[pousr]_|github_pat_)[a-z0-9_-]{16,}"
    r"|\b\d{7,12}:[a-z0-9_-]{28,}\b|(?<!\w)[a-z0-9_-]{43}=(?!\w)"
    r"|\b(?:akia|asia)[a-z0-9]{16}\b|\b(?:bearer|basic)\s+[a-z0-9+/_.=-]{16,}"
    r"|\w[\w.+-]*@[\w.-]+\.[a-z]{2,}|://"
)


def safe_feedback_comment(
    comment: str, body: str, subject: str | None, protected: tuple[str, ...]
) -> bool:
    if (
        not 1 <= len(comment) <= FEEDBACK_COMMENT_LIMIT
        or not safe_content(comment, multiline=True)
        or _PRIVATE_COMMENT.search(comment)
        or any(secret and secret in comment for secret in protected)
    ):
        return False
    normalized = " ".join(comment.casefold().split())
    return all(
        not text or " ".join(text.casefold().split()) not in normalized
        for text in (body, subject)
        if text and text.strip()
    )
