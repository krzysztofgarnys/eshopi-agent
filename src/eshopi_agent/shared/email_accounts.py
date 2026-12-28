"""Validated account inputs and provider-independent endpoint settings."""

import re
from dataclasses import dataclass, field

IMAP_INTEGRATION = "imap"
SHARED_REPLACEMENT = "use replace-shared-password"


@dataclass(frozen=True)
class AccountConfig:
    alias: str
    host: str = field(repr=False)
    port: int
    login: str = field(repr=False)

    @classmethod
    def parse(
        cls, alias: str, host: str, port: int | None, login: str
    ) -> "AccountConfig":
        alias = alias.strip().lower()
        try:
            host = host.removesuffix(".").encode("idna").decode("ascii").lower()
        except UnicodeError:
            raise ValueError("Invalid account configuration") from None
        port = 993 if port is None else port
        if (
            not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,31}", alias)
            or not 1 <= port <= 65535
            or not 1 <= len(host) <= 253
            or not all(
                re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label)
                for label in host.split(".")
            )
            or not 1 <= len(login) <= 254
            or not login.isascii()
            or any(not 32 <= ord(ch) <= 126 for ch in login)
        ):
            raise ValueError("Invalid account configuration")
        return cls(alias, host, port, login)


@dataclass(frozen=True)
class SmtpEndpoint:
    host: str = field(repr=False)
    port: int
    tls_mode: str
    login: str = field(repr=False)
