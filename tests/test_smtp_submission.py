import asyncio
import io
import json
import smtplib
import subprocess
import sys
from email import policy
from email.parser import BytesParser
from unittest.mock import MagicMock
from uuid import uuid4

import pytest

from eshopi_agent.integrations import smtp as smtp_transport
from eshopi_agent.integrations.smtp import (
    SmtpFailure,
    mime_message,
    prepare_envelope,
    submit_data,
)
from eshopi_agent.shared.outbound_email import MessageContent


def test_rejected_recipient_cannot_reach_data() -> None:
    message = MessageContent(
        recipients=("a@example.test", "b@example.test"), subject="Subject", body="body"
    )
    client = MagicMock()
    client.mail.return_value = (250, b"")
    client.rcpt.side_effect = [(250, b""), (550, b"private provider response")]
    with pytest.raises(SmtpFailure, match="envelope_rejected"):
        prepare_envelope(client, "shop@example.test", message)
    client.data.assert_not_called()


def test_exact_mime_and_safe_final_outcomes() -> None:
    message = MessageContent(
        recipients=("Buyer@example.test",),
        subject="Zażółć",
        body=" leading\n\n trailing ",
    )
    mime = mime_message(uuid4(), "shop@example.test", message)
    decoded = BytesParser(policy=policy.default).parsebytes(mime)
    assert decoded.get_content() == message.body.replace("\n", "\r\n")
    assert str(decoded["Subject"]) == message.subject
    assert str(decoded["To"]) == "Buyer@example.test"
    client = MagicMock()
    client.data.side_effect = [
        (250, b""),
        (451, b""),
        smtplib.SMTPServerDisconnected(),
        (252, b""),
    ]
    assert [submit_data(client, mime) for _ in range(4)] == [
        "accepted",
        "smtp_rejected",
        "acknowledgement_unverified",
        "acknowledgement_unverified",
    ]


@pytest.mark.parametrize(
    "reply", [b"250invalid\r\n", b"250 continued\n", b"250-first\r\n550 last\r\n"]
)
def test_malformed_final_response_is_uncertain(reply: bytes) -> None:
    client = smtp_transport.StrictSMTP()
    client.file = io.BytesIO(b"354 go ahead\r\n" + reply)
    client.putcmd = MagicMock()  # type: ignore[method-assign]
    client.send = MagicMock()  # type: ignore[method-assign]
    assert submit_data(client, b"test") == "acknowledgement_unverified"


@pytest.mark.parametrize("cancel", [True, False])
def test_smtp_child_is_killed_and_reaped(
    cancel: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    process = subprocess.Popen(
        [sys.executable, "-I", "-c", "import time; time.sleep(20)"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
    )
    monkeypatch.setattr(smtp_transport, "_start", lambda: process)
    monkeypatch.setattr(smtp_transport, "TRANSPORT_SECONDS", 5 if cancel else 0.1)

    async def scenario() -> None:
        async with smtp_transport.smtp_child() as child:
            operation = asyncio.create_task(child.begin({"fixture": True}))
            if cancel:
                await asyncio.sleep(0)
                operation.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await operation
            else:
                assert await operation == ""
        assert process.poll() is not None

    asyncio.run(scenario())


def test_quit_failure_keeps_positive_final_reply(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    client = MagicMock()
    client.mail.return_value = (250, b"")
    client.rcpt.return_value = (250, b"")
    client.data.return_value = (250, b"")
    client.quit.side_effect = smtplib.SMTPServerDisconnected()
    connection = MagicMock()
    connection.return_value.__enter__.return_value = client
    monkeypatch.setattr(smtp_transport, "connect", connection)
    request = {
        "id": str(uuid4()),
        "from_address": "shop@example.test",
        "content": MessageContent(
            recipients=("buyer@example.test",), subject="subject", body="body"
        ).model_dump_json(),
        "endpoint": {
            "host": "smtp.example.test",
            "port": 465,
            "tls_mode": "implicit-tls",
            "login": "fixture",
        },
        "password": "fixture",
    }
    incoming = io.BytesIO(json.dumps(request).encode() + b"\ndata\n")
    monkeypatch.setattr(sys, "stdin", MagicMock(buffer=incoming))
    assert smtp_transport.run_smtp_child() == 0
    assert capsys.readouterr().out.splitlines() == ["ready", "accepted"]
    client.quit.assert_called_once()
