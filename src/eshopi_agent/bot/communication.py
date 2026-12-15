"""Transport-independent authorization and reply policy."""

from typing import Literal

type MessageKind = Literal["start", "text"]


def is_authorized(
    configured_user_id: int, sender_id: int | None, is_private: bool
) -> bool:
    return (
        is_private
        and type(sender_id) is int
        and sender_id > 0
        and sender_id == configured_user_id
    )


def reply_for(kind: MessageKind) -> str:
    return "eshopi-agent is ready." if kind == "start" else "Message received."
