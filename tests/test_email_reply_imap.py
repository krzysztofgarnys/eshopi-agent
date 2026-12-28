from unittest.mock import Mock, call

import pytest

from eshopi_agent.integrations import imap as email_imap
from eshopi_agent.integrations.imap import reply_envelope


def test_reply_envelope_uses_one_reply_to_and_validated_parent_chain() -> None:
    data = (
        b"From: Sender <from@example.test>\r\n"
        b"Reply-To: Buyer <reply@example.test>\r\n"
        b"Message-ID: <parent@example.test>\r\n"
        b"References: <first@example.test>\r\n\r\n"
    )
    envelope = reply_envelope(data, "Re: Question")
    assert envelope is not None
    assert envelope.recipient == "reply@example.test"
    assert envelope.subject == "Re: Question"
    assert envelope.thread.references == (
        "<first@example.test>",
        "<parent@example.test>",
    )


def test_reply_envelope_rejects_multiple_recipients_and_forged_headers() -> None:
    data = b"From: Buyer <from@example.test>\r\nMessage-ID: <parent@example.test>\r\n"
    assert (
        reply_envelope(
            data + b"Reply-To: one@example.test, two@example.test\r\n\r\n", "Question"
        )
        is None
    )
    assert (
        reply_envelope(
            data + b"Message-ID: <duplicate@example.test>\r\n\r\n", "Question"
        )
        is None
    )
    assert (
        reply_envelope(data + b"References: <bad id@example.test>\r\n\r\n", "Question")
        is None
    )


def test_recent_discovery_uses_read_only_sparse_uids_and_peek(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = Mock()
    client.select.return_value = ("OK", [])
    client.response.side_effect = lambda name: (
        name,
        {"READ-ONLY": [b""], "UIDVALIDITY": [b"7"], "UIDNEXT": [b"400"]}[name],
    )
    raw = b"Subject: Same subject\r\n\r\n"

    def fetch(command: str, uid: str, fields: str) -> tuple[str, list[object]]:
        assert command == "FETCH"
        if fields == "(UID INTERNALDATE)":
            assert uid == "144:399"
            return "OK", [
                b'1 (UID 150 INTERNALDATE " 1-Jan-2026 10:00:00 +0000")',
                b'9 (INTERNALDATE " 2-Jan-2026 10:00:00 +0000" UID 399)',
            ]
        assert "BODY.PEEK[HEADER.FIELDS (SUBJECT)]" in fields
        prefix = (
            f"1 (UID {uid} BODY[HEADER.FIELDS (SUBJECT)]<0> {{{len(raw)}}}".encode()
        )
        return "OK", [(prefix, raw), b")"]

    client.uid.side_effect = fetch
    monkeypatch.setattr(email_imap, "ContentIMAP", Mock(return_value=client))
    result = email_imap._read_recent(
        "imap.example.test", 993, "fixture-login", "fixture-password"
    )
    assert result == {
        "namespace": 7,
        "messages": [
            {
                "uid": 399,
                "received_at": "2026-01-02T10:00:00+00:00",
                "subject": "Same subject",
            },
            {
                "uid": 150,
                "received_at": "2026-01-01T10:00:00+00:00",
                "subject": "Same subject",
            },
        ],
    }
    assert client.select.call_args == call("INBOX", readonly=True)
    client.logout.assert_called_once()
    client.shutdown.assert_called_once()
