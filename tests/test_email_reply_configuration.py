import pytest

from eshopi_agent.bot.runtime import BotSettings
from eshopi_agent.worker.runtime import WorkerSettings


def test_reply_generation_requires_explicit_runtime_opt_in() -> None:
    env = {
        "TELEGRAM_BOT_TOKEN": "123456:example-test-token",
        "TELEGRAM_AUTHORIZED_USER_ID": "42",
        "ESHOPI_DATABASE_URL": "postgresql+psycopg://test@localhost/reply_test",
    }
    assert not BotSettings.from_env(env).reply_enabled
    assert not WorkerSettings.from_env(env).reply_enabled
    env["ESHOPI_EMAIL_REPLY_ENABLED"] = "true"
    with pytest.raises(ValueError, match="requires task management"):
        BotSettings.from_env(env)
    with pytest.raises(ValueError, match="requires its protected provider"):
        WorkerSettings.from_env(env)
    env.update(
        ESHOPI_TASKS_ENABLED="true",
        OPENAI_API_KEY="fixture-value",
        OPENAI_MODEL="fixture-model",
        ESHOPI_CREDENTIAL_KEY="fixture-value",
    )
    assert BotSettings.from_env(env).reply_enabled
    worker = WorkerSettings.from_env(env)
    assert worker.reply_enabled
    assert not worker.classification_enabled
