from typing import cast
from unittest.mock import Mock

import pytest

from eshopi_agent.worker.email_imap import (
    BODY_BYTES,
    ContentIMAP,
    ImapFailure,
    _fetch_literal,
    _plain_part,
    _read_content,
    _structure,
)


def test_selects_inline_plain_text_and_skips_attachment_payloads() -> None:
    raw = (
        b'(("TEXT" "PLAIN" ("NAME" "FILE") NIL NIL "7BIT" 3 1 NIL ("ATTACHMENT" NIL))'
        b'("TEXT" "PLAIN" ("CHARSET" "UTF-8") NIL NIL "7BIT" 7 1 NIL NIL) '
        b'"MIXED" NIL NIL)'
    )
    assert _plain_part(_structure(raw)) == ("2", "utf-8", "7BIT", 7)
    assert (
        _plain_part(_structure(b'("TEXT" "HTML" NIL NIL NIL "7BIT" 10 1 NIL NIL)'))
        is None
    )
    with pytest.raises(ImapFailure):
        _structure(b"(" * 100)


def test_content_fetch_checks_uid_partial_offset_and_literal_bounds() -> None:
    client = Mock()
    client.uid.return_value = ("OK", [(b"1 (UID 7 BODY[2]<0> {3}", b"abc"), b")"])
    assert _fetch_literal(cast(ContentIMAP, client), 7, "2", 4) == b"abc"
    client.uid.assert_called_once_with("FETCH", "7", "(UID BODY.PEEK[2]<0.4>)")
    for reference in (b"UID 8 BODY[2]<0>", b"UID 7 BODY[2]<1>", b"UID 7 BODY[3]<0>"):
        client.uid.return_value = ("OK", [(b"1 (" + reference + b" {3}", b"abc"), b")"])
        with pytest.raises(ImapFailure):
            _fetch_literal(cast(ContentIMAP, client), 7, "2", 4)
    content = ContentIMAP.__new__(ContentIMAP)
    content.literal_limit = BODY_BYTES
    content._remaining = BODY_BYTES
    with pytest.raises(ImapFailure):
        content.read(BODY_BYTES + 1)


def test_namespace_change_stops_before_content_fetch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = Mock()
    client.select.return_value = ("OK", [])
    client.response.side_effect = [(None, [b""]), (None, [b"12"])]
    monkeypatch.setattr(
        "eshopi_agent.worker.email_imap.ContentIMAP", lambda *args, **kwargs: client
    )
    with pytest.raises(ImapFailure) as error:
        _read_content("imap.test", 993, "fixture", "fixture", 11, 7)
    assert error.value.namespace == 12
    client.select.assert_called_once_with("INBOX", readonly=True)
    client.uid.assert_not_called()
