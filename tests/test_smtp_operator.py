import argparse
from unittest.mock import AsyncMock, MagicMock

import pytest

from eshopi_agent.integrations.smtp import SmtpFailure
from eshopi_agent.persistence.email.smtp_profiles import (
    PostgresSmtpProfiles,
    SmtpSettings,
)
from eshopi_agent.shared.email_accounts import SmtpEndpoint
from eshopi_agent.worker import email_accounts
from eshopi_agent.worker.credential_crypto import KEY_ENV
from tests.fixtures.credential_store import TEST_KEY, scoped_store
from tests.fixtures.email_monitoring import isolated_database
from tests.fixtures.outbound_email import configured_queue
from tests.test_scheduled_repository import run


def test_legacy_replacement_directs_shared_operator_before_prompt(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = MagicMock()
    store.__aenter__ = AsyncMock(return_value=store)
    store.__aexit__ = AsyncMock(return_value=None)
    store.password_target = AsyncMock(return_value=MagicMock(shared=True, revision=1))
    store.set_password = AsyncMock()
    prompt = MagicMock(side_effect=AssertionError("unexpected credential prompt"))
    monkeypatch.setattr(email_accounts, "PostgresEmailAccounts", lambda url: store)
    monkeypatch.setattr(email_accounts, "protected_input", prompt)
    monkeypatch.setenv(
        "ESHOPI_DATABASE_URL", "postgresql+psycopg://fixture@localhost/fixture_test"
    )
    monkeypatch.delenv(KEY_ENV, raising=False)

    async def scenario() -> None:
        result = await email_accounts.run_command(
            argparse.Namespace(action="replace-password", target="shop")
        )
        assert "replace-shared-password" in result
        prompt.assert_not_called()
        store.set_password.assert_not_awaited()

    run(scenario())


@pytest.mark.postgres
def test_shared_operator_validates_both_before_rotating(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(KEY_ENV, TEST_KEY)
    monkeypatch.setattr(email_accounts, "protected_input", lambda prompt: "new-shared")
    with isolated_database() as (url, _, _):

        async def scenario() -> None:
            async with (
                configured_queue(url) as (_, _, cipher),
                scoped_store(PostgresSmtpProfiles(url), url) as profiles,
            ):
                snapshot = await profiles.snapshot("outbox")
                assert snapshot is not None
                settings = SmtpSettings(
                    SmtpEndpoint(
                        "smtp.example.test", 465, "implicit-tls", snapshot.imap_login
                    ),
                    "outbox@example.test",
                    "shared",
                    True,
                )
                await profiles.save(snapshot, settings, "imap-fixture", cipher)
                before = await profiles.snapshot("outbox")
                assert before is not None
                checks = []

                async def imap(host: str, port: int, login: str, password: str) -> None:
                    assert (host, port, login, password) == (
                        "imap.example.test",
                        993,
                        snapshot.imap_login,
                        "new-shared",
                    )
                    assert await profiles.snapshot("outbox") == before
                    checks.append("imap")

                async def smtp(endpoint: SmtpEndpoint, password: str) -> None:
                    assert (endpoint, password) == (settings.endpoint, "new-shared")
                    assert await profiles.snapshot("outbox") == before
                    checks.append("smtp")

                monkeypatch.setattr(email_accounts, "verify_imap", imap)
                rejection = AsyncMock(side_effect=SmtpFailure("connection_failed"))
                monkeypatch.setattr(email_accounts, "verify_smtp", rejection)
                shared = argparse.Namespace(
                    action="replace-shared-password", target="outbox"
                )
                with pytest.raises(SmtpFailure, match="connection_failed"):
                    await email_accounts.run_smtp_command(profiles, shared)
                assert checks == ["imap"]
                rejection.assert_awaited_once()
                assert await profiles.snapshot("outbox") == before
                checks.clear()
                monkeypatch.setattr(email_accounts, "verify_smtp", smtp)
                assert (
                    await email_accounts.run_smtp_command(profiles, shared) == "saved"
                )
                assert checks == ["imap", "smtp"]
                after = await profiles.snapshot("outbox")
                assert after is not None and after.smtp_binding is not None
                assert (
                    await profiles.password(after, after.imap_binding, cipher)
                    == "new-shared"
                )
                assert (
                    await profiles.password(after, after.smtp_binding, cipher)
                    == "new-shared"
                )
                imap_revision, smtp_revision, profile_revision = (
                    before.imap_revision,
                    before.smtp_revision,
                    before.profile_revision,
                )
                assert imap_revision and smtp_revision and profile_revision
                assert (
                    after.imap_revision,
                    after.smtp_revision,
                    after.profile_revision,
                ) == (
                    imap_revision + 1,
                    smtp_revision + 1,
                    profile_revision + 1,
                )

        run(scenario())
