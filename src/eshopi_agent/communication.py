"""Transport-independent authorization and reply policy."""

import re
from collections.abc import Mapping
from typing import Literal

type MessageKind = Literal["start", "text"]


def telegram_identity(env: Mapping[str, str]) -> tuple[str, int]:
    token = env.get("TELEGRAM_BOT_TOKEN", "")
    if not re.fullmatch(r"[0-9]+:[A-Za-z0-9_-]+", token):
        raise ValueError("TELEGRAM_BOT_TOKEN is missing or malformed")
    user_id = env.get("TELEGRAM_AUTHORIZED_USER_ID", "")
    if not re.fullmatch(r"[0-9]{1,19}", user_id) or not 0 < int(user_id) <= 2**63 - 1:
        raise ValueError("TELEGRAM_AUTHORIZED_USER_ID must be a positive numeric ID")
    return token, int(user_id)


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
