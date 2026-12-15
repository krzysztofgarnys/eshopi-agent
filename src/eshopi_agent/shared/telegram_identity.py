"""Validate the Telegram identity used by both application processes."""

import re
from collections.abc import Mapping


def telegram_identity(env: Mapping[str, str]) -> tuple[str, int]:
    token = env.get("TELEGRAM_BOT_TOKEN", "")
    if not re.fullmatch(r"[0-9]+:[A-Za-z0-9_-]+", token):
        raise ValueError("TELEGRAM_BOT_TOKEN is missing or malformed")
    user_id = env.get("TELEGRAM_AUTHORIZED_USER_ID", "")
    if not re.fullmatch(r"[0-9]{1,19}", user_id) or not 0 < int(user_id) <= 2**63 - 1:
        raise ValueError("TELEGRAM_AUTHORIZED_USER_ID must be a positive numeric ID")
    return token, int(user_id)
