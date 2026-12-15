"""Bounded read-only IMAP discovery. Network work runs in a disposable child."""

import asyncio
import imaplib
import json
import os
import re
import ssl
import subprocess
import sys
from contextlib import suppress
from dataclasses import asdict, dataclass, field
from enum import StrEnum

UID_MAX = 2**32 - 1
WINDOW = 256
READ_SECONDS = 15
INPUT_BYTES = 8192
RESPONSE_BYTES = 128 * 1024


class FailureKind(StrEnum):
    TEMPORARY = "email_unavailable"
    CREDENTIALS = "email_credentials"
    TLS = "email_tls"
    PROTOCOL = "email_protocol"


class ImapFailure(Exception):
    def __init__(self, kind: FailureKind) -> None:
        super().__init__(kind.value)
        self.kind = kind


@dataclass(frozen=True)
class ReadCursor:
    uidvalidity: int | None = None
    scanned_through: int = 0
    reset_uidvalidity: int | None = None


@dataclass(frozen=True)
class MailboxSnapshot:
    uidvalidity: int
    scanned_through: int
    uids: tuple[int, ...] = ()


@dataclass(frozen=True)
class Endpoint:
    host: str = field(repr=False)
    port: int
    login: str = field(repr=False)
    credential_ref: str = field(repr=False)


class BoundedIMAP(imaplib.IMAP4_SSL):
    def __init__(
        self, host: str, port: int, *, ssl_context: ssl.SSLContext, timeout: float
    ) -> None:
        self._remaining = RESPONSE_BYTES
        super().__init__(host, port, ssl_context=ssl_context, timeout=timeout)

    def readline(self) -> bytes:
        line: bytes = self.file.readline(self._remaining + 1)
        if len(line) > self._remaining:
            raise ImapFailure(FailureKind.PROTOCOL)
        self._remaining -= len(line)
        return line

    def read(self, size: int) -> bytes:
        # UID-only reads and authentication never require a message literal.
        raise ImapFailure(FailureKind.PROTOCOL)


def _number(client: imaplib.IMAP4_SSL, code: str) -> int:
    _, values = client.response(code)
    if (
        len(values) != 1
        or values[0] is None
        or not re.fullmatch(rb"[0-9]{1,10}", values[0])
    ):
        raise ImapFailure(FailureKind.PROTOCOL)
    number = int(values[0])
    if not 1 <= number <= UID_MAX:
        raise ImapFailure(FailureKind.PROTOCOL)
    return number


def discover(client: imaplib.IMAP4_SSL, cursor: ReadCursor) -> MailboxSnapshot:
    status, _ = client.select("INBOX", readonly=True)
    _, readonly = client.response("READ-ONLY")
    if status != "OK" or not readonly or any(value is None for value in readonly):
        raise ImapFailure(FailureKind.PROTOCOL)
    namespace = _number(client, "UIDVALIDITY")
    upper = _number(client, "UIDNEXT") - 1
    if (
        cursor.uidvalidity != namespace
        or cursor.reset_uidvalidity is not None
        or upper <= cursor.scanned_through
    ):
        return MailboxSnapshot(namespace, upper)
    low = cursor.scanned_through + 1
    high = min(upper, low + WINDOW - 1)
    result, values = client.uid("FETCH", f"{low}:{high}", "(UID)")
    if result != "OK":
        raise ImapFailure(FailureKind.PROTOCOL)
    uids: set[int] = set()
    if values != [None]:
        for value in values:
            if not isinstance(value, bytes):
                raise ImapFailure(FailureKind.PROTOCOL)
            match = re.fullmatch(rb"[1-9][0-9]* \(UID ([0-9]{1,10})\)", value)
            if match is not None:
                uid = int(match[1])
                if not low <= uid <= high:
                    raise ImapFailure(FailureKind.PROTOCOL)
                uids.add(uid)
                continue
            flags = re.fullmatch(
                rb"[1-9][0-9]* \((?:UID ([0-9]{1,10}) )?FLAGS \([^()\r\n]*\)(?: UID ([0-9]{1,10}))?\)",
                value,
            )
            if flags is None or (flags[1] is not None and flags[2] is not None):
                raise ImapFailure(FailureKind.PROTOCOL)
            # Some servers include a flag update with a requested UID. Count the
            # positive in-window identity once and discard all flags.
            if (identity := flags[1] or flags[2]) is not None:
                uid = int(identity)
                if low <= uid <= high:
                    uids.add(uid)
    return MailboxSnapshot(namespace, high, tuple(sorted(uids)))


def read_mailbox(
    host: str, port: int, login: str, password: str, cursor: ReadCursor
) -> MailboxSnapshot:
    if not 1 <= len(password) <= 1024 or any(
        not 32 <= ord(ch) <= 126 for ch in password
    ):
        raise ImapFailure(FailureKind.CREDENTIALS)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.load_default_certs()
    client = None
    try:
        client = BoundedIMAP(host, port, ssl_context=context, timeout=5.0)
        try:
            client.login(login, password)
        except imaplib.IMAP4.abort:
            raise ImapFailure(FailureKind.TEMPORARY) from None
        except imaplib.IMAP4.error:
            raise ImapFailure(FailureKind.CREDENTIALS) from None
        return discover(client, cursor)
    except ssl.SSLError:
        raise ImapFailure(FailureKind.TLS) from None
    except (OSError, imaplib.IMAP4.abort):
        raise ImapFailure(FailureKind.TEMPORARY) from None
    except imaplib.IMAP4.error:
        raise ImapFailure(FailureKind.PROTOCOL) from None
    finally:
        if client is not None:
            with suppress(OSError, imaplib.IMAP4.error, ImapFailure):
                client.logout()
            with suppress(OSError):
                client.shutdown()


def _subprocess_read(
    endpoint: Endpoint, password: str, cursor: ReadCursor, budget: float
) -> MailboxSnapshot:
    payload = json.dumps(
        {
            "host": endpoint.host,
            "port": endpoint.port,
            "login": endpoint.login,
            "password": password,
            "cursor": asdict(cursor),
        }
    ).encode("ascii")
    if len(payload) > INPUT_BYTES:
        raise ImapFailure(FailureKind.CREDENTIALS)
    try:
        result = subprocess.run(
            [sys.executable, "-I", "-B", "-m", "eshopi_agent.worker.email_imap"],
            input=payload,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env={key: os.environ[key] for key in ("SYSTEMROOT",) if key in os.environ},
            timeout=budget,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        raise ImapFailure(FailureKind.TEMPORARY) from None
    if result.returncode or len(result.stdout) > INPUT_BYTES:
        raise ImapFailure(FailureKind.PROTOCOL)
    try:
        output = json.loads(result.stdout)
        if "failure" in output:
            raise ImapFailure(FailureKind(output["failure"]))
        return MailboxSnapshot(
            output["uidvalidity"], output["scanned_through"], tuple(output["uids"])
        )
    except (KeyError, TypeError, ValueError):
        raise ImapFailure(FailureKind.PROTOCOL) from None


async def scan(
    endpoint: Endpoint, password: str, cursor: ReadCursor, budget: float
) -> MailboxSnapshot:
    if budget <= 0:
        raise ImapFailure(FailureKind.TEMPORARY)
    child = asyncio.create_task(
        asyncio.to_thread(
            _subprocess_read, endpoint, password, cursor, min(budget, READ_SECONDS)
        )
    )
    try:
        return await asyncio.shield(child)
    except asyncio.CancelledError:
        # The subprocess timeout kills and reaps it before freeing the worker slot.
        with suppress(ImapFailure):
            await child
        raise


def _child_main() -> int:
    try:
        request = json.loads(sys.stdin.buffer.read(INPUT_BYTES + 1))
        request["cursor"] = ReadCursor(**request["cursor"])
        output = asdict(read_mailbox(**request))
    except ImapFailure as error:
        output = {"failure": error.kind.value}
    except Exception:
        output = {"failure": FailureKind.PROTOCOL.value}
    print(json.dumps(output))
    return 0


if __name__ == "__main__":
    raise SystemExit(_child_main())
