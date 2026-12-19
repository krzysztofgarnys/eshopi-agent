"""Mandatory TLS and a bounded child process for SMTP submission."""

import asyncio
import base64
import imaplib
import json
import os
import re
import smtplib
import socket
import ssl
import subprocess
import sys
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager, contextmanager, suppress
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from email.header import Header
from email.message import EmailMessage
from email.policy import SMTP
from email.utils import format_datetime
from threading import Timer
from uuid import UUID

from eshopi_agent.shared.outbound_email import MessageContent, mailbox
from eshopi_agent.worker.email_imap import BoundedIMAP, ImapFailure

MAX_INPUT = 48_000
TRANSPORT_SECONDS = 30
OPERATION_SECONDS = 8
CONNECTION_FAILURES = frozenset(
    {"connection_failed", "tls_failed", "authentication_failed"}
)


def _strict_reply(self: smtplib.SMTP) -> tuple[int, bytes]:
    if self.file is None:
        assert isinstance(self.sock, socket.socket)
        self.file = self.sock.makefile("rb")
    code = None
    lines = []
    for _ in range(50):
        line = self.file.readline(513)
        match = re.fullmatch(rb"([2-5][0-9]{2})(?:([ -])([^\r\n]*))?\r\n", line)
        if len(line) > 512 or match is None:
            break
        current = int(match[1])
        if code is not None and current != code:
            break
        code = current
        lines.append(match[3] or b"")
        if match[2] != b"-":
            return code, b"\n".join(lines)
    self.close()
    raise smtplib.SMTPServerDisconnected("Invalid SMTP reply")


class StrictSMTP(smtplib.SMTP):
    getreply = _strict_reply


class StrictSMTPSSL(smtplib.SMTP_SSL):
    getreply = _strict_reply


class SmtpFailure(Exception):
    pass


@dataclass(frozen=True)
class SmtpEndpoint:
    host: str = field(repr=False)
    port: int
    tls_mode: str
    login: str = field(repr=False)


@contextmanager
def connect(endpoint: SmtpEndpoint, password: str) -> Iterator[smtplib.SMTP]:
    client: smtplib.SMTP | None = None
    context = ssl.create_default_context()
    try:
        if endpoint.tls_mode == "implicit-tls":
            client = StrictSMTPSSL(
                endpoint.host, endpoint.port, timeout=OPERATION_SECONDS, context=context
            )
        elif endpoint.tls_mode == "starttls":
            client = StrictSMTP(endpoint.host, endpoint.port, timeout=OPERATION_SECONDS)
        else:
            raise SmtpFailure("connection_failed")
        if client.ehlo()[0] != 250:
            raise SmtpFailure("connection_failed")
        if endpoint.tls_mode == "starttls":
            if (
                not client.has_extn("starttls")
                or client.starttls(context=context)[0] != 220
            ):
                raise SmtpFailure("tls_failed")
            if client.ehlo()[0] != 250:
                raise SmtpFailure("connection_failed")
        try:
            if client.login(endpoint.login, password)[0] != 235:
                raise SmtpFailure("authentication_failed")
        except (
            smtplib.SMTPAuthenticationError,
            smtplib.SMTPNotSupportedError,
            UnicodeError,
        ):
            raise SmtpFailure("authentication_failed") from None
        yield client
    except ssl.SSLError:
        raise SmtpFailure("tls_failed") from None
    except (OSError, smtplib.SMTPException, UnicodeError, ValueError):
        raise SmtpFailure("connection_failed") from None
    finally:
        if client is not None:
            with suppress(OSError):
                client.close()


def verify(endpoint: SmtpEndpoint, password: str) -> None:
    with connect(endpoint, password):
        pass


def mime_message(job_id: UUID, sender: str, content: MessageContent) -> bytes:
    message = EmailMessage(policy=SMTP.clone(refold_source="none"))
    if content.thread is not None:
        message.set_raw("In-Reply-To", content.thread.parent)
        message.set_raw("References", "\r\n ".join(content.thread.references))
    message["From"] = mailbox(sender)
    message["To"] = ", ".join(content.recipients)
    subject = Header(content.subject, "utf-8", header_name="Subject").encode(
        linesep="\r\n"
    )
    message.set_raw("Subject", subject)
    message["Message-ID"] = f"<{job_id}@{sender.rsplit('@', 1)[1]}>"
    message["Date"] = format_datetime(datetime.now(UTC))
    message["MIME-Version"] = "1.0"
    message["Content-Type"] = 'text/plain; charset="utf-8"'
    message["Content-Transfer-Encoding"] = "base64"
    canonical = content.body.replace("\r\n", "\n").replace("\n", "\r\n")
    message.set_payload(base64.encodebytes(canonical.encode("utf-8")).decode("ascii"))
    return message.as_bytes()


def prepare_envelope(
    client: smtplib.SMTP, sender: str, content: MessageContent
) -> None:
    if client.mail(sender)[0] != 250:
        raise SmtpFailure("envelope_rejected")
    for address in content.recipients:
        if client.rcpt(address)[0] not in {250, 251}:
            raise SmtpFailure("envelope_rejected")


def submit_data(client: smtplib.SMTP, message: bytes) -> str:
    try:
        code, _ = client.data(message)
    except smtplib.SMTPDataError as error:
        if 400 <= error.smtp_code <= 599:
            return "smtp_rejected"
        return "acknowledgement_unverified"
    except (OSError, smtplib.SMTPException, ValueError):
        return "acknowledgement_unverified"
    if code == 250:
        return "accepted"
    if 400 <= code <= 599:
        return "smtp_rejected"
    return "acknowledgement_unverified"


def _child_main() -> int:
    try:
        raw = sys.stdin.buffer.readline(MAX_INPUT + 1)
        if len(raw) > MAX_INPUT:
            return 1
        data = json.loads(raw)
        if data.get("verify_imap") is True:
            _verify_imap(data["host"], data["port"], data["login"], data["password"])
            print("verified", flush=True)
            return 0
        endpoint = SmtpEndpoint(**data["endpoint"])
        password = data["password"]
        if data.get("verify") is True:
            verify(endpoint, password)
            print("verified", flush=True)
            return 0
        sender = mailbox(data["from_address"])
        content = MessageContent.model_validate_json(data["content"])
        message = mime_message(UUID(data["id"]), sender, content)
        with connect(endpoint, password) as client:
            prepare_envelope(client, sender, content)
            print("ready", flush=True)
            if sys.stdin.buffer.readline(16) != b"data\n":
                return 1
            print(submit_data(client, message), flush=True)
            with suppress(OSError, smtplib.SMTPException):
                client.quit()
        return 0
    except SmtpFailure as error:
        print(str(error), flush=True)
        return 0
    except (KeyError, TypeError, ValueError, OSError):
        return 1


def _start() -> subprocess.Popen[bytes]:
    return subprocess.Popen(
        [sys.executable, "-I", "-B", "-m", "eshopi_agent.worker.smtp_transport"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        env={key: os.environ[key] for key in ("SYSTEMROOT",) if key in os.environ},
    )


class Submission:
    def __init__(self, process: subprocess.Popen[bytes]) -> None:
        self.process = process

    async def _exchange(self, value: bytes) -> str:
        def exchange() -> str:
            assert self.process.stdin is not None and self.process.stdout is not None
            try:
                self.process.stdin.write(value + b"\n")
                self.process.stdin.flush()
                return self.process.stdout.readline(64).decode("ascii").strip()
            except (OSError, UnicodeError):
                return ""

        io = asyncio.create_task(asyncio.to_thread(exchange))
        try:
            return await asyncio.shield(io)
        except asyncio.CancelledError:
            self.kill()
            await io
            raise

    def kill(self) -> None:
        with suppress(OSError):
            self.process.kill()

    async def begin(self, data: dict[str, object]) -> str:
        payload = json.dumps(data).encode("ascii")
        if len(payload) >= MAX_INPUT:
            return "connection_failed"
        return await self._exchange(payload)

    async def submit(self) -> str:
        return await self._exchange(b"data")


@asynccontextmanager
async def smtp_child() -> AsyncIterator[Submission]:
    try:
        child = Submission(_start())
    except OSError:
        raise SmtpFailure("connection_failed") from None
    timer = Timer(TRANSPORT_SECONDS, child.kill)
    timer.start()
    try:
        yield child
    finally:
        timer.cancel()
        child.kill()
        await asyncio.to_thread(child.process.wait)
        if child.process.stdin is not None:
            with suppress(OSError):
                child.process.stdin.close()
        if child.process.stdout is not None:
            child.process.stdout.close()


async def verify_smtp(endpoint: SmtpEndpoint, password: str) -> None:
    async with smtp_child() as child:
        result = await child.begin(
            {"endpoint": asdict(endpoint), "password": password, "verify": True}
        )
        if result != "verified":
            raise SmtpFailure(
                result if result in CONNECTION_FAILURES else "connection_failed"
            )


def _verify_imap(host: str, port: int, login: str, password: str) -> None:
    if not 1 <= len(password) <= 1024 or any(
        not 32 <= ord(ch) <= 126 for ch in password
    ):
        raise SmtpFailure("imap_verification_failed")
    client = None
    try:
        client = BoundedIMAP(
            host,
            port,
            ssl_context=ssl.create_default_context(),
            timeout=OPERATION_SECONDS,
        )
        status, _ = client.login(login, password)
        if status != "OK":
            raise SmtpFailure("imap_verification_failed")
    except (OSError, imaplib.IMAP4.error, ImapFailure, UnicodeError, ValueError):
        raise SmtpFailure("imap_verification_failed") from None
    finally:
        if client is not None:
            with suppress(OSError):
                client.shutdown()


async def verify_imap(host: str, port: int, login: str, password: str) -> None:
    async with smtp_child() as child:
        result = await child.begin(
            {
                "verify_imap": True,
                "host": host,
                "port": port,
                "login": login,
                "password": password,
            }
        )
        if result != "verified":
            raise SmtpFailure("imap_verification_failed")


if __name__ == "__main__":
    raise SystemExit(_child_main())
