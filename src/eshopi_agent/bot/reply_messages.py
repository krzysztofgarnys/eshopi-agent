"""Render the existing Telegram text for reply store outcomes."""

from uuid import UUID

from eshopi_agent.persistence.email.reply_requests import (
    QueuedReplyRequest,
    ReplyRequestStatus,
)
from eshopi_agent.persistence.email.reply_store import DraftChange

NO_MATCH = "No eligible email reply item matched that reference."
REPLY_FAILURES = {
    "draft_unavailable": "Try specifying Language: en or Language: pl, or edit the existing draft.",
    "source_unavailable": "The original could not be read as a supported plain-text email.",
    "generation_unverified": "The earlier model request could not be verified. Send a new draft request if needed.",
    "unsafe_reply_inputs": "Remove sensitive data or contact information from your instructions and facts.",
    "draft_changed": "The draft changed while the revision was being generated.",
}


def render_reply_request(queued: QueuedReplyRequest | None) -> str:
    if queued is None:
        return NO_MATCH
    if queued.kind == "open_draft":
        return f"Reply draft {queued.id} is already open."
    if queued.kind == "pending":
        return "A draft request for that message is already active."
    return f"Email reply request {queued.id}"


def render_reply_request_status(
    status: ReplyRequestStatus | None, discovery: bool
) -> str:
    if status is None:
        return NO_MATCH
    if status.expired_before_processing:
        return "Email reply request expired."
    if status.state != "completed":
        reason = REPLY_FAILURES.get(status.safe_reason or "", status.safe_reason or "")
        return f"Email reply request: {status.state}. {reason}".rstrip()
    if not discovery:
        return f"Reply draft {status.draft_id}"
    return (
        "\n".join(
            f"{status.account_alias} | {ref.received_at.isoformat()} | {ref.subject or '(no subject)'} | {ref.id}"
            for ref in status.references
        )
        or "No recent email references are available."
    )


def render_draft_change(draft_id: UUID, change: DraftChange) -> str:
    if change is None:
        return NO_MATCH
    if change == "discarded":
        return "Reply draft discarded."
    if change == "shortening_unavailable":
        return change
    return f"Reply draft {draft_id} updated to revision {change}."


def render_reply_policy_change(changed: bool, enable: bool) -> str:
    if not changed:
        return NO_MATCH
    if enable:
        return "Mailbox AI reply authorization enabled."
    return "Mailbox AI reply authorization revoked."
