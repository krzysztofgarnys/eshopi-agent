"""Transaction-scoped persistence of bound and encrypted credentials."""

from uuid import UUID, uuid4

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from eshopi_agent.persistence.email.account_models import (
    CredentialKeyCheckRow,
    CredentialRow,
)
from eshopi_agent.worker.credential_crypto import (
    VERSION,
    Binding,
    CredentialCipher,
    CredentialError,
)


async def verify_credential_key(
    session: AsyncSession, cipher: CredentialCipher, *, initialize: bool = False
) -> None:
    check = await session.get(CredentialKeyCheckRow, 1)
    if check is None and initialize:
        populated = await session.scalar(
            select(select(CredentialRow.account_id).exists())
        )
        if not populated:
            challenge = uuid4()
            await session.execute(
                insert(CredentialKeyCheckRow)
                .values(
                    id=1,
                    deployment_challenge=challenge,
                    encryption_key_check=cipher.key_check(challenge),
                )
                .on_conflict_do_nothing()
            )
        # A concurrent initializer can commit between the first lookup and this one.
        check = await session.get(CredentialKeyCheckRow, 1)
    if check is None:
        raise CredentialError("missing_key_check")
    cipher.verify_key(check.deployment_challenge, check.encryption_key_check)


async def load_credential_record(
    session: AsyncSession, integration: str, account_id: UUID
) -> CredentialRow | None:
    return await session.get(CredentialRow, (integration, account_id))


async def read_bound_password(
    session: AsyncSession, cipher: CredentialCipher, binding: Binding
) -> str:
    await verify_credential_key(session, cipher)
    credential = await load_credential_record(
        session, binding.integration, binding.account_id
    )
    if credential is None:
        raise CredentialError("missing_credential")
    return cipher.decrypt(
        binding, credential.envelope_version, credential.revision, credential.ciphertext
    )


async def save_bound_password(
    session: AsyncSession,
    cipher: CredentialCipher,
    binding: Binding,
    password: str,
    *,
    expected_revision: int | None = None,
    previous_binding: Binding | None = None,
) -> bool:
    if previous_binding is not None and (
        previous_binding.integration != binding.integration
        or previous_binding.account_id != binding.account_id
        or expected_revision is None
    ):
        raise CredentialError("credential_conflict")
    await verify_credential_key(session, cipher, initialize=True)
    revision = 1 if expected_revision is None else expected_revision + 1
    values = dict(
        envelope_version=VERSION,
        revision=revision,
        ciphertext=cipher.encrypt(binding, revision, password),
    )
    if expected_revision is None:
        statement = (
            insert(CredentialRow)
            .values(
                integration=binding.integration, account_id=binding.account_id, **values
            )
            .on_conflict_do_nothing()
        )
        return (
            await session.scalar(statement.returning(CredentialRow.revision))
            is not None
        )
    existing = await load_credential_record(
        session, binding.integration, binding.account_id
    )
    if existing is None or existing.revision != expected_revision:
        return False
    cipher.decrypt(
        previous_binding or binding,
        existing.envelope_version,
        existing.revision,
        existing.ciphertext,
    )
    update_statement = (
        update(CredentialRow)
        .where(
            CredentialRow.integration == binding.integration,
            CredentialRow.account_id == binding.account_id,
            CredentialRow.revision == expected_revision,
        )
        .values(**values)
        .returning(CredentialRow.revision)
    )
    return await session.scalar(update_statement) is not None
