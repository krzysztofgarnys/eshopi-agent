from uuid import uuid4

import pytest

from eshopi_agent.worker.credential_crypto import (
    Binding,
    CredentialCipher,
    CredentialError,
)
from tests.fixtures.credential_store import TEST_KEY


def test_bound_password_round_trip_and_rejection() -> None:
    cipher = CredentialCipher(TEST_KEY)
    binding = Binding("imap", uuid4(), "shop.example.test", 993)
    token = cipher.encrypt(binding, 1, "password-sentinel")
    assert b"password-sentinel" not in token
    assert cipher.decrypt(binding, 1, 1, token) == "password-sentinel"
    for other in (
        Binding("imap", uuid4(), binding.host, 993),
        Binding("imap", binding.account_id, "other.example.test", 993),
        Binding("other", binding.account_id, binding.host, 993),
    ):
        with pytest.raises(CredentialError, match="invalid_credential"):
            cipher.decrypt(other, 1, 1, token)
    for version, revision, data in ((2, 1, token), (1, 2, token), (1, 1, b"corrupt")):
        with pytest.raises(CredentialError, match="invalid_credential"):
            cipher.decrypt(binding, version, revision, data)


def test_validate_key_and_verifier() -> None:
    cipher = CredentialCipher(TEST_KEY)
    challenge = uuid4()
    token = cipher.key_check(challenge)
    cipher.verify_key(challenge, token)
    with pytest.raises(CredentialError, match="invalid_key"):
        cipher.verify_key(uuid4(), token)
    with pytest.raises(CredentialError, match="invalid_key"):
        CredentialCipher(TEST_KEY + "!").verify_key(challenge, token)
