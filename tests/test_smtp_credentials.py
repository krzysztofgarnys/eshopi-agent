import pytest
from cryptography.fernet import Fernet
from sqlalchemy import text

from eshopi_agent.persistence.email import smtp_profiles
from eshopi_agent.persistence.email.accounts import PostgresEmailAccounts
from eshopi_agent.persistence.email.credentials import save_bound_password
from eshopi_agent.persistence.email.smtp_profiles import (
    PostgresSmtpProfiles,
    SmtpSettings,
)
from eshopi_agent.shared.email_accounts import AccountConfig, SmtpEndpoint
from eshopi_agent.shared.outbound_email import mailbox
from eshopi_agent.worker.credential_crypto import CredentialCipher, CredentialError
from tests.fixtures.credential_store import scoped_store
from tests.fixtures.email_monitoring import isolated_database
from tests.fixtures.outbound_email import configured_queue
from tests.test_scheduled_repository import run


@pytest.mark.postgres
def test_shared_password_replacement_is_fenced_and_atomic(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    run(_exercise_shared_rotation(monkeypatch))


async def _exercise_shared_rotation(monkeypatch: pytest.MonkeyPatch) -> None:
    with isolated_database() as (url, connection, _):
        cipher = CredentialCipher(Fernet.generate_key().decode())
        async with (
            scoped_store(PostgresEmailAccounts(url), url) as accounts,
            scoped_store(PostgresSmtpProfiles(url), url) as smtp,
        ):
            config = AccountConfig.parse("shop", "imap.example.test", 993, "shop")
            assert await accounts.provision(config, "original", cipher)
            initial = await smtp.snapshot("shop")
            assert initial is not None
            settings = SmtpSettings(
                SmtpEndpoint("smtp.example.test", 465, "implicit-tls", "shop"),
                mailbox("shop@example.test"),
                "shared",
                True,
            )
            await smtp.save(initial, settings, "original", cipher)
            target = await accounts.password_target("shop")
            assert target is not None and target.shared
            with pytest.raises(CredentialError, match="replace-shared-password"):
                await accounts.set_password(target, "shop", "wrong", cipher)
            snapshot = await smtp.snapshot("shop")
            assert snapshot is not None

            async def fail_second(*args, **kwargs):  # type: ignore[no-untyped-def]
                if args[2].integration == "smtp":
                    return False
                return await save_bound_password(*args, **kwargs)

            with monkeypatch.context() as patch:
                patch.setattr(smtp_profiles, "save_bound_password", fail_second)
                with pytest.raises(CredentialError, match="credential_conflict"):
                    await smtp.save(
                        snapshot, settings, "rollback", cipher, replace_shared=True
                    )
            assert await smtp.snapshot("shop") == snapshot
            assert (
                await smtp.password(snapshot, snapshot.imap_binding, cipher)
                == "original"
            )
            await smtp.save(
                snapshot, settings, "replacement", cipher, replace_shared=True
            )
            with pytest.raises(CredentialError, match="credential_conflict"):
                await smtp.save(
                    snapshot, settings, "stale", cipher, replace_shared=True
                )
            current = await smtp.snapshot("shop")
            assert current is not None
            for binding in (current.imap_binding, current.smtp_binding):
                assert binding is not None
                assert await smtp.password(current, binding, cipher) == "replacement"
            assert (
                current.imap_revision,
                current.smtp_revision,
                current.profile_revision,
            ) == (2, 2, 2)
            assert (
                connection.scalar(
                    text("SELECT authorization_generation FROM email_accounts")
                )
                == 1
            )


@pytest.mark.postgres
def test_separate_replacements_keep_independent_revisions() -> None:
    with isolated_database() as (url, _, _):

        async def scenario() -> None:
            async with (
                configured_queue(url) as (_, _, cipher),
                scoped_store(PostgresEmailAccounts(url), url) as accounts,
                scoped_store(PostgresSmtpProfiles(url), url) as profiles,
            ):
                before = await profiles.snapshot("outbox")
                target = await accounts.password_target("outbox")
                assert (
                    before is not None
                    and before.settings is not None
                    and target is not None
                )
                assert not target.shared
                assert await accounts.set_password(
                    target, before.imap_login, "new-imap", cipher
                )
                # The verified separate SMTP configuration remains current after an IMAP rotation.
                await profiles.save(before, before.settings, "new-smtp", cipher)
                after = await profiles.snapshot("outbox")
                assert after is not None and after.smtp_binding is not None
                assert (
                    after.imap_revision,
                    after.smtp_revision,
                    after.profile_revision,
                ) == (2, 2, 2)
                assert (
                    await profiles.password(after, after.imap_binding, cipher)
                    == "new-imap"
                )
                assert (
                    await profiles.password(after, after.smtp_binding, cipher)
                    == "new-smtp"
                )

        run(scenario())
