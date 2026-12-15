"""Worker-only Fernet envelopes and deployment key checks."""

import base64
import binascii
import json
from dataclasses import dataclass, field
from uuid import UUID

from cryptography.fernet import Fernet, InvalidToken

KEY_ENV = "ESHOPI_CREDENTIAL_KEY"
VERSION = 1


class CredentialError(ValueError):
    """Contains a categorical error only."""


@dataclass(frozen=True)
class Binding:
    integration: str
    account_id: UUID
    host: str = field(repr=False)
    port: int

    def context(self, revision: int) -> list[str | int]:
        return [
            VERSION,
            self.integration,
            str(self.account_id),
            self.host,
            self.port,
            revision,
        ]


class CredentialCipher:
    def __init__(self, key: str) -> None:
        try:
            if (
                len(key) != 44
                or base64.urlsafe_b64encode(
                    base64.b64decode(key, altchars=b"-_", validate=True)
                ).decode("ascii")
                != key
            ):
                raise ValueError
            self._fernet = Fernet(key)
        except (ValueError, binascii.Error):
            raise CredentialError("invalid_key") from None

    def encrypt(self, binding: Binding, revision: int, password: str) -> bytes:
        if (
            not password
            or len(password) > 4096
            or any(c in password for c in "\x00\r\n")
        ):
            raise CredentialError("invalid_password")
        return self._fernet.encrypt(
            json.dumps([*binding.context(revision), password]).encode()
        )

    def decrypt(
        self, binding: Binding, version: int, revision: int, token: bytes
    ) -> str:
        try:
            if version != VERSION:
                raise ValueError
            payload = json.loads(self._fernet.decrypt(token))
            if (
                not isinstance(payload, list)
                or payload[:-1] != binding.context(revision)
                or not isinstance(payload[-1], str)
                or not payload[-1]
            ):
                raise ValueError
            return payload[-1]
        except (InvalidToken, ValueError, TypeError, RecursionError):
            raise CredentialError("invalid_credential") from None

    @staticmethod
    def _challenge(challenge: UUID) -> bytes:
        return b"eshopi-credential-store:" + challenge.bytes

    def key_check(self, challenge: UUID) -> bytes:
        return self._fernet.encrypt(self._challenge(challenge))

    def verify_key(self, challenge: UUID, token: bytes) -> None:
        try:
            if self._fernet.decrypt(token) != self._challenge(challenge):
                raise InvalidToken
        except InvalidToken:
            raise CredentialError("invalid_key") from None
