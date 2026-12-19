import pytest

from eshopi_agent.bot.runtime import BotSettings


def test_conversational_replies_are_bot_opt_in_and_require_reply_drafting() -> None:
    env = {
        "TELEGRAM_BOT_TOKEN": "123456:example-test-token",
        "TELEGRAM_AUTHORIZED_USER_ID": "42",
    }
    assert not BotSettings.from_env(env).conversational_replies
    env["ESHOPI_CONVERSATIONAL_REPLIES_ENABLED"] = "true"
    with pytest.raises(ValueError, match="require email reply drafting"):
        BotSettings.from_env(env)
    env.update(ESHOPI_EMAIL_REPLY_ENABLED="true", ESHOPI_TASKS_ENABLED="true")
    assert BotSettings.from_env(env).conversational_replies
