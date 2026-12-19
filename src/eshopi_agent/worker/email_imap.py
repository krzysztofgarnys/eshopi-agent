"""Bounded read-only IMAP discovery. Network work runs in a disposable child."""

import asyncio
import base64
import binascii
import imaplib
import json
import os
import quopri
import re
import ssl
import subprocess
import sys
from contextlib import suppress
from dataclasses import asdict, dataclass, field
from datetime import datetime
from email.header import decode_header
from email.parser import BytesParser
from email.policy import default
from enum import StrEnum
from threading import Timer

from eshopi_agent.shared.email_reply import MESSAGE_ID, ReplyEnvelope, ReplyThread
from eshopi_agent.shared.outbound_email import mailbox, safe_content

UID_MAX = 2**32 - 1
WINDOW = 256
READ_SECONDS = 15
INPUT_BYTES = 8192
RESPONSE_BYTES = 128 * 1024
BODY_BYTES = 16 * 1024
SUBJECT_BYTES = 4096
CONTENT_OUTPUT_BYTES = 24 * 1024


class FailureKind(StrEnum):
    TEMPORARY = "email_unavailable"
    CREDENTIALS = "email_credentials"
    TLS = "email_tls"
    PROTOCOL = "email_protocol"


class ImapFailure(Exception):
    def __init__(self, kind: FailureKind, namespace: int | None = None) -> None:
        super().__init__(kind.value)
        self.kind = kind
        self.namespace = namespace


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


@dataclass(frozen=True)
class MailContent:
    subject: str = field(repr=False)
    body: str = field(repr=False)


@dataclass(frozen=True)
class RecentMessage:
    uid: int
    received_at: datetime
    subject: str = field(repr=False)


def reply_envelope(raw: bytes, subject: str) -> ReplyEnvelope | None:
    headers = BytesParser(policy=default).parsebytes(raw, headersonly=True)
    if headers.defects:
        return None
    try:
        fields = headers.get_all("Reply-To") or headers.get_all("From") or []
        if len(fields) != 1 or fields[0].defects or len(fields[0].addresses) != 1:
            return None
        if any(group.display_name is not None for group in fields[0].groups):
            return None
        recipient = mailbox(fields[0].addresses[0].addr_spec)
        parents = headers.get_all("Message-ID") or []
        if len(parents) != 1 or parents[0].defects:
            return None
        parent = str(parents[0]).strip()
        if not MESSAGE_ID.fullmatch(parent):
            return None
        chains = headers.get_all("References") or headers.get_all("In-Reply-To") or []
        if len(chains) > 1:
            return None
        chain = str(chains[0]).split() if chains else []
        if any(not MESSAGE_ID.fullmatch(item) for item in chain):
            return None
        if "References" not in headers and len(chain) > 1:
            return None
        refs = [item for item in dict.fromkeys(chain) if item != parent][-9:] + [parent]
        while len(refs) > 1 and len(" ".join(refs)) > 1000:
            refs.pop(0)
        title = "Re: " + re.sub(r"^(?:re:\s*)+", "", subject.strip(), flags=re.I)
        if not safe_content(title) or not title[4:].strip():
            return None
        return ReplyEnvelope(recipient, title, ReplyThread(parent, tuple(refs)))
    except (AttributeError, ValueError):
        return None


class ContentIMAP(BoundedIMAP):
    literal_limit = 0

    def read(self, size: int) -> bytes:
        if (
            not 0 <= size <= min(self.literal_limit, self._remaining)
            or not self.literal_limit
        ):
            raise ImapFailure(FailureKind.PROTOCOL)
        self._remaining -= size
        data: bytes = self.file.read(size)
        if len(data) != size:
            raise ImapFailure(FailureKind.PROTOCOL)
        return data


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


_STRUCTURE_TOKEN = re.compile(rb'\s*(\(|\)|"(?:[^"\\\r\n]|\\[\\"])*"|[^\s()"{]+)')
_CHARSETS = {
    "ascii": "ascii",
    "us-ascii": "ascii",
    "utf-8": "utf-8",
    "iso-8859-1": "iso-8859-1",
    "windows-1252": "cp1252",
}
type Structure = str | list[Structure]


def _structure(raw: bytes) -> list[Structure]:
    stack: list[list[Structure]] = [[]]
    offset = 0
    tokens = 0
    while offset < len(raw):
        match = _STRUCTURE_TOKEN.match(raw, offset)
        tokens += 1
        if match is None or tokens > 1024:
            raise ImapFailure(FailureKind.PROTOCOL)
        token = match[1]
        offset = match.end()
        if token == b"(":
            if len(stack) >= 12:
                raise ImapFailure(FailureKind.PROTOCOL)
            node: list[Structure] = []
            stack[-1].append(node)
            stack.append(node)
        elif token == b")":
            if len(stack) == 1:
                return stack[0]
            stack.pop()
        else:
            stack[-1].append(token.strip(b'"').decode("ascii"))
        if len(stack) == 1 and stack[0] and isinstance(stack[0][0], list):
            if raw[offset:].strip():
                raise ImapFailure(FailureKind.PROTOCOL)
            return stack[0][0]
    raise ImapFailure(FailureKind.PROTOCOL)


def _inline(disposition: Structure) -> bool:
    return disposition == "NIL" or (
        isinstance(disposition, list) and disposition[:1] == ["INLINE"]
    )


def _plain_part(
    node: list[Structure],
    prefix: str = "",
) -> tuple[str, str, str, int] | None:
    if node and isinstance(node[0], list):
        children: list[list[Structure]] = []
        for child in node:
            if not isinstance(child, list):
                break
            children.append(child)
        index = len(children)
        if len(node) <= index + 2 or not _inline(node[index + 2]):
            return None
        for number, child in enumerate(children, 1):
            part = _plain_part(child, f"{prefix}.{number}" if prefix else str(number))
            if part is not None:
                return part
        return None
    if len(node) < 10 or node[:2] != ["TEXT", "PLAIN"] or not _inline(node[9]):
        return None
    attributes = node[2]
    charset = "ascii"
    if isinstance(attributes, list):
        if len(attributes) % 2:
            return None
        for key, value in zip(attributes[::2], attributes[1::2], strict=True):
            if key == "NAME":
                return None
            if key == "CHARSET":
                if not isinstance(value, str) or value.lower() not in _CHARSETS:
                    return None
                charset = _CHARSETS[value.lower()]
    encoding, size = node[5:7]
    if not isinstance(encoding, str) or encoding not in {
        "7BIT",
        "8BIT",
        "BASE64",
        "QUOTED-PRINTABLE",
    }:
        return None
    if (
        not isinstance(size, str)
        or not size.isdecimal()
        or len(size) > 5
        or not 1 <= int(size) < BODY_BYTES
    ):
        return None
    return prefix or "1", charset, encoding, int(size)


def _fetch_literal(client: ContentIMAP, uid: int, section: str, limit: int) -> bytes:
    client.literal_limit = limit
    try:
        status, values = client.uid(
            "FETCH", str(uid), f"(UID BODY.PEEK[{section}]<0.{limit}>)"
        )
    finally:
        client.literal_limit = 0
    if status != "OK" or len(values) != 2 or not isinstance(values[0], tuple):
        raise ImapFailure(FailureKind.PROTOCOL)
    header, data = values[0]
    trailer = values[1]
    reference = re.escape(f"BODY[{section}]<0>".encode())
    before = (
        rb"[1-9][0-9]* \(UID " + str(uid).encode() + rb" " + reference + rb" \{(\d+)\}"
    )
    after = rb"[1-9][0-9]* \(" + reference + rb" \{(\d+)\}"
    before_match = re.fullmatch(before, header, re.IGNORECASE)
    after_match = re.fullmatch(after, header, re.IGNORECASE)
    correct = (
        before_match
        if trailer == b")"
        else after_match
        if trailer == f" UID {uid})".encode()
        else None
    )
    if correct is None or int(correct[1]) != len(data) or len(data) >= limit:
        raise ImapFailure(FailureKind.PROTOCOL)
    return bytes(data)


def _subject(raw: bytes) -> str:
    if not raw.strip():
        return ""
    match = re.fullmatch(
        rb"Subject:[ \t]*(.*?)(?:\r\n\r\n|\r\n)", raw, re.IGNORECASE | re.DOTALL
    )
    if not match:
        raise ImapFailure(FailureKind.PROTOCOL)
    folded = re.sub(rb"\r\n[ \t]+", b" ", match[1])
    if b"\r" in folded or b"\n" in folded:
        raise ImapFailure(FailureKind.PROTOCOL)
    chunks = []
    for value, encoding in decode_header(folded.decode("utf-8")):
        if isinstance(value, bytes):
            chunks.append(value.decode(_CHARSETS[(encoding or "ascii").lower()]))
        else:
            chunks.append(value)
    return " ".join("".join(chunks).split())[:240]


def _read_content(
    host: str, port: int, login: str, password: str, uidvalidity: int, uid: int
) -> MailContent:
    content, _ = _read_exact(host, port, login, password, uidvalidity, uid)
    return content


def _read_exact(
    host: str,
    port: int,
    login: str,
    password: str,
    uidvalidity: int,
    uid: int,
    *,
    reply: bool = False,
) -> tuple[MailContent, ReplyEnvelope | None]:
    if not 1 <= uid <= UID_MAX or not 1 <= uidvalidity <= UID_MAX:
        raise ImapFailure(FailureKind.PROTOCOL)
    if not 1 <= len(password) <= 1024 or any(
        not 32 <= ord(ch) <= 126 for ch in password
    ):
        raise ImapFailure(FailureKind.CREDENTIALS)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.load_default_certs()
    client = None
    try:
        client = ContentIMAP(host, port, ssl_context=context, timeout=5.0)
        client.login(login, password)
        status, _ = client.select("INBOX", readonly=True)
        _, readonly = client.response("READ-ONLY")
        if status != "OK" or not readonly or any(value is None for value in readonly):
            raise ImapFailure(FailureKind.PROTOCOL)
        namespace = _number(client, "UIDVALIDITY")
        if namespace != uidvalidity:
            raise ImapFailure(FailureKind.PROTOCOL, namespace)
        status, records = client.uid("FETCH", str(uid), "(UID BODYSTRUCTURE)")
        if status != "OK" or len(records) != 1 or not isinstance(records[0], bytes):
            raise ImapFailure(FailureKind.PROTOCOL)
        match = re.fullmatch(
            rb"[1-9][0-9]* \((?:UID (\d+) BODYSTRUCTURE (\(.*\))|BODYSTRUCTURE (\(.*\)) UID (\d+))\)",
            records[0],
            re.IGNORECASE,
        )
        if match is None or int(match[1] or match[4]) != uid:
            raise ImapFailure(FailureKind.PROTOCOL)
        part = _plain_part(_structure((match[2] or match[3]).upper()))
        if part is None:
            raise ImapFailure(FailureKind.PROTOCOL)
        section, charset, encoding, size = part
        subject = _subject(
            _fetch_literal(client, uid, "HEADER.FIELDS (SUBJECT)", SUBJECT_BYTES)
        )
        payload = _fetch_literal(client, uid, section, BODY_BYTES)
        if len(payload) != size:
            raise ImapFailure(FailureKind.PROTOCOL)
        if encoding == "BASE64":
            payload = base64.b64decode(b"".join(payload.split()), validate=True)
        if encoding == "QUOTED-PRINTABLE":
            payload = quopri.decodestring(payload)
        content = MailContent(subject, payload.decode(charset)[:4000])
        envelope = None
        if reply:
            headers = _fetch_literal(
                client,
                uid,
                "HEADER.FIELDS (REPLY-TO FROM MESSAGE-ID REFERENCES IN-REPLY-TO)",
                SUBJECT_BYTES,
            )
            envelope = reply_envelope(headers, subject)
        return content, envelope
    except ssl.SSLError:
        raise ImapFailure(FailureKind.TLS) from None
    except (OSError, imaplib.IMAP4.abort):
        raise ImapFailure(FailureKind.TEMPORARY) from None
    except (imaplib.IMAP4.error, LookupError, ValueError, binascii.Error):
        raise ImapFailure(FailureKind.PROTOCOL) from None
    finally:
        if client is not None:
            with suppress(OSError, imaplib.IMAP4.error, ImapFailure):
                client.logout()
            with suppress(OSError):
                client.shutdown()


def _content_child(
    endpoint: Endpoint, password: str, uidvalidity: int, uid: int, budget: float
) -> MailContent:
    result = _content_request(
        endpoint, password, budget, uidvalidity=uidvalidity, uid=uid
    )
    subject, body = result.get("subject"), result.get("body")
    if not isinstance(subject, str) or not isinstance(body, str):
        raise ImapFailure(FailureKind.PROTOCOL)
    return MailContent(subject, body)


def _content_request(
    endpoint: Endpoint, password: str, budget: float, **fields: object
) -> dict[str, object]:
    payload = json.dumps(
        {
            "host": endpoint.host,
            "port": endpoint.port,
            "login": endpoint.login,
            "password": password,
            **fields,
        }
    ).encode("ascii")
    if len(payload) > INPUT_BYTES:
        raise ImapFailure(FailureKind.CREDENTIALS)
    try:
        with subprocess.Popen(
            [sys.executable, "-I", "-B", "-m", "eshopi_agent.worker.email_imap"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env={key: os.environ[key] for key in ("SYSTEMROOT",) if key in os.environ},
        ) as child:
            timer = Timer(budget, child.kill)
            timer.start()
            try:
                assert child.stdin is not None and child.stdout is not None
                child.stdin.write(payload)
                child.stdin.close()
                output = child.stdout.read(CONTENT_OUTPUT_BYTES + 1)
                if len(output) > CONTENT_OUTPUT_BYTES:
                    child.kill()
                    raise ImapFailure(FailureKind.PROTOCOL)
                if child.wait() != 0:
                    raise ImapFailure(FailureKind.TEMPORARY)
            finally:
                timer.cancel()
    except OSError:
        raise ImapFailure(FailureKind.TEMPORARY) from None
    try:
        result = json.loads(output)
        if not isinstance(result, dict):
            raise ImapFailure(FailureKind.PROTOCOL)
        if "failure" in result:
            raise ImapFailure(FailureKind(result["failure"]), result.get("namespace"))
        return result
    except (KeyError, TypeError, ValueError):
        raise ImapFailure(FailureKind.PROTOCOL) from None


async def read_content(
    endpoint: Endpoint, password: str, uidvalidity: int, uid: int, budget: float
) -> MailContent:
    if budget <= 0:
        raise ImapFailure(FailureKind.TEMPORARY)
    child = asyncio.create_task(
        asyncio.to_thread(
            _content_child,
            endpoint,
            password,
            uidvalidity,
            uid,
            min(budget, READ_SECONDS),
        )
    )
    try:
        return await asyncio.shield(child)
    except asyncio.CancelledError:
        with suppress(ImapFailure):
            await child
        raise


def _read_recent(host: str, port: int, login: str, password: str) -> dict[str, object]:
    if not 1 <= len(password) <= 1024 or any(
        not 32 <= ord(ch) <= 126 for ch in password
    ):
        raise ImapFailure(FailureKind.CREDENTIALS)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.load_default_certs()
    client = ContentIMAP(host, port, ssl_context=context, timeout=5.0)
    try:
        client.login(login, password)
        status, _ = client.select("INBOX", readonly=True)
        _, readonly = client.response("READ-ONLY")
        if status != "OK" or not readonly or any(value is None for value in readonly):
            raise ImapFailure(FailureKind.PROTOCOL)
        namespace = _number(client, "UIDVALIDITY")
        high = _number(client, "UIDNEXT") - 1
        low = max(1, high - WINDOW + 1)
        records: list[dict[str, object]] = []
        if high == 0:
            return {"namespace": namespace, "messages": records}
        status, rows = client.uid("FETCH", f"{low}:{high}", "(UID INTERNALDATE)")
        if status != "OK":
            raise ImapFailure(FailureKind.PROTOCOL)
        identities: dict[int, datetime] = {}
        for row in rows:
            if row is None:
                continue
            match = re.fullmatch(
                rb'[1-9][0-9]* \((?:UID (\d+) INTERNALDATE "([^"]+)"|INTERNALDATE "([^"]+)" UID (\d+))\)',
                row,
            )
            if match is None:
                raise ImapFailure(FailureKind.PROTOCOL)
            uid = int(match[1] or match[4])
            if not low <= uid <= high or uid in identities:
                raise ImapFailure(FailureKind.PROTOCOL)
            identities[uid] = datetime.strptime(
                (match[2] or match[3]).decode("ascii").strip(), "%d-%b-%Y %H:%M:%S %z"
            )
        for uid in sorted(identities, reverse=True)[:10]:
            subject = _subject(
                _fetch_literal(client, uid, "HEADER.FIELDS (SUBJECT)", SUBJECT_BYTES)
            )
            records.append(
                {
                    "uid": uid,
                    "received_at": identities[uid].isoformat(),
                    "subject": subject[:160],
                }
            )
        return {"namespace": namespace, "messages": records}
    finally:
        with suppress(OSError, imaplib.IMAP4.error, ImapFailure):
            client.logout()
        with suppress(OSError):
            client.shutdown()


async def _reply_request(
    endpoint: Endpoint, password: str, budget: float, **fields: object
) -> dict[str, object]:
    if budget <= 0:
        raise ImapFailure(FailureKind.TEMPORARY)
    task = asyncio.create_task(
        asyncio.to_thread(
            _content_request, endpoint, password, min(budget, READ_SECONDS), **fields
        )
    )
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        with suppress(ImapFailure):
            await task
        raise


async def recent_messages(
    endpoint: Endpoint, password: str, budget: float
) -> tuple[int, list[RecentMessage]]:
    data = await _reply_request(endpoint, password, budget, recent=True)
    namespace, messages = data.get("namespace"), data.get("messages")
    if not isinstance(namespace, int) or not isinstance(messages, list):
        raise ImapFailure(FailureKind.PROTOCOL)
    try:
        return namespace, [
            RecentMessage(
                item["uid"],
                datetime.fromisoformat(item["received_at"]),
                item["subject"],
            )
            for item in messages
        ]
    except (KeyError, TypeError, ValueError):
        raise ImapFailure(FailureKind.PROTOCOL) from None


async def read_reply_source(
    endpoint: Endpoint, password: str, uidvalidity: int, uid: int, budget: float
) -> tuple[MailContent, ReplyEnvelope | None]:
    data = await _reply_request(
        endpoint, password, budget, uidvalidity=uidvalidity, uid=uid, reply=True
    )
    try:
        subject, body = data["subject"], data["body"]
        if not isinstance(subject, str) or not isinstance(body, str):
            raise ValueError
        envelope = data["envelope"]
        validated = None
        if isinstance(envelope, dict):
            thread = ReplyThread(
                envelope["thread"]["parent"], tuple(envelope["thread"]["references"])
            )
            validated = ReplyEnvelope(
                mailbox(envelope["recipient"]), envelope["subject"], thread
            )
        return MailContent(subject, body), validated
    except (KeyError, TypeError, ValueError):
        raise ImapFailure(FailureKind.PROTOCOL) from None


def _child_main() -> int:
    try:
        raw = sys.stdin.buffer.read(INPUT_BYTES + 1)
        if len(raw) > INPUT_BYTES:
            raise ImapFailure(FailureKind.PROTOCOL)
        request = json.loads(raw)
        if "cursor" in request:
            request["cursor"] = ReadCursor(**request["cursor"])
            output = asdict(read_mailbox(**request))
        elif request.pop("recent", False):
            output = _read_recent(**request)
        elif request.pop("reply", False):
            content, envelope = _read_exact(**request, reply=True)
            output = {
                **asdict(content),
                "envelope": asdict(envelope) if envelope else None,
            }
        else:
            output = asdict(_read_content(**request))
    except ImapFailure as error:
        output = {"failure": error.kind.value, "namespace": error.namespace}
    except Exception:
        output = {"failure": FailureKind.PROTOCOL.value}
    sys.stdout.buffer.write(
        json.dumps(output, ensure_ascii=False).encode("utf-8") + b"\n"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(_child_main())
