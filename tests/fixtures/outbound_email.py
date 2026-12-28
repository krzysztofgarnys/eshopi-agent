from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from sqlalchemy.engine import URL

from eshopi_agent.persistence.email.accounts import PostgresEmailAccounts
from eshopi_agent.persistence.email.outbound_queue import PostgresOutboundQueue
from eshopi_agent.persistence.email.smtp_profiles import (
    PostgresSmtpProfiles,
    SmtpSettings,
)
from eshopi_agent.shared.email_accounts import AccountConfig, SmtpEndpoint
from eshopi_agent.shared.outbound_email import ApprovedEmail, MessageContent
from eshopi_agent.worker.credential_crypto import CredentialCipher
from tests.fixtures.credential_store import TEST_KEY, scoped_store


@asynccontextmanager
async def configured_queue(
    url: URL, operator_role: str | None = None, bot_role: str | None = None
) -> AsyncIterator[tuple[PostgresOutboundQueue, ApprovedEmail, CredentialCipher]]:
    cipher = CredentialCipher(TEST_KEY)
    async with (
        scoped_store(PostgresEmailAccounts(url), url, operator_role) as accounts,
        scoped_store(PostgresSmtpProfiles(url), url, operator_role) as profiles,
        scoped_store(PostgresOutboundQueue(url), url, bot_role) as queue,
    ):
        assert await accounts.provision(
            AccountConfig.parse("outbox", "imap.example.test", 993, "imap-login"),
            "imap-fixture",
            cipher,
        )
        snapshot = await profiles.snapshot("outbox")
        assert snapshot is not None
        await profiles.save(
            snapshot,
            SmtpSettings(
                SmtpEndpoint("smtp.example.test", 465, "implicit-tls", "smtp-login"),
                "outbox@example.test",
                "separate",
                True,
            ),
            "smtp-fixture",
            cipher,
        )
        sender = await queue.sender("outbox")
        assert sender is not None
        yield (
            queue,
            ApprovedEmail(
                sender=sender,
                content=MessageContent(
                    recipients=("Buyer@example.test",),
                    subject="Private subject",
                    body="Private body\n",
                ),
            ),
            cipher,
        )
