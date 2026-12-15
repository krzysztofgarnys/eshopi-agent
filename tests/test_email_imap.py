import asyncio
from io import BytesIO
from subprocess import TimeoutExpired
from unittest.mock import Mock, patch

import pytest

from eshopi_agent.worker.email_imap import (
    BoundedIMAP,
    Endpoint,
    FailureKind,
    ImapFailure,
    MailboxSnapshot,
    ReadCursor,
    _subprocess_read,
    discover,
    read_mailbox,
    scan,
)


def test_baseline_and_bounded_sparse_search() -> None:
    client = Mock()
    client.select.return_value = ("OK", [b"8"])
    client.response.side_effect = [
        ("READ-ONLY", [b""]),
        ("UIDVALIDITY", [b"7"]),
        ("UIDNEXT", [b"1000"]),
    ]
    assert discover(client, ReadCursor()) == MailboxSnapshot(7, 999)
    client.uid.assert_not_called()
    client.select.assert_called_once_with("INBOX", readonly=True)
    client.response.side_effect = [
        ("READ-ONLY", [b""]),
        ("UIDVALIDITY", [b"7"]),
        ("UIDNEXT", [b"1000"]),
    ]
    client.uid.return_value = (
        "OK",
        [b"1 (UID 102 FLAGS (\\Seen))", b"1 (UID 102)", b"2 (UID 350)"],
    )
    assert discover(client, ReadCursor(7, 100)) == MailboxSnapshot(7, 356, (102, 350))
    client.uid.assert_called_once_with("FETCH", "101:356", "(UID)")


@pytest.mark.parametrize(
    "data", [[b"1 (UID 9)"], [b"1 (BODY[] Unexpected)"], [None, b"1 (UID 11)"]]
)
def test_malformed_or_out_of_range_response_does_not_advance(
    data: list[bytes | None],
) -> None:
    client = Mock()
    client.select.return_value = ("OK", [b"2"])
    client.response.side_effect = [
        ("READ-ONLY", [b""]),
        ("UIDVALIDITY", [b"7"]),
        ("UIDNEXT", [b"30"]),
    ]
    client.uid.return_value = ("OK", data)
    with pytest.raises(ImapFailure):
        discover(client, ReadCursor(7, 10))


def test_tls_context_requires_trust_and_hostname() -> None:
    with patch("eshopi_agent.worker.email_imap.BoundedIMAP") as connect:
        client = connect.return_value
        client.login.return_value = ("OK", [b""])
        client.select.return_value = ("OK", [b"0"])
        client.response.side_effect = [
            ("READ-ONLY", [b""]),
            ("UIDVALIDITY", [b"7"]),
            ("UIDNEXT", [b"1"]),
        ]
        assert read_mailbox(
            "shop.example.test", 993, "a b", "test-only", ReadCursor()
        ) == MailboxSnapshot(7, 0)
        context = connect.call_args.kwargs["ssl_context"]
        assert context.check_hostname and context.verify_mode != 0
        client.login.assert_called_once_with("a b", "test-only")
        client.logout.assert_called_once()


def test_hanging_child_is_killed_by_subprocess_timeout_without_secret_in_argv() -> None:
    with patch("eshopi_agent.worker.email_imap.subprocess.run") as child:
        child.side_effect = TimeoutExpired(["placeholder"], 1)
        with pytest.raises(ImapFailure) as failure:
            _subprocess_read(
                Endpoint("shop.example.test", 993, "user", "SHOP"),
                "fixture-private",
                ReadCursor(),
                1,
            )
        assert failure.value.kind == FailureKind.TEMPORARY
        assert child.call_args.kwargs["timeout"] == 1
        assert "fixture-private" not in repr(child.call_args.args)
        assert "fixture-private" not in repr(child.call_args.kwargs["env"])
        assert b"fixture-private" in child.call_args.kwargs["input"]


def test_read_budget_rejects_an_oversized_frame() -> None:
    client = BoundedIMAP.__new__(BoundedIMAP)
    client.file = BytesIO(b"0123456789\r\n")
    client._remaining = 4
    with pytest.raises(ImapFailure) as failure:
        client.readline()
    assert failure.value.kind == FailureKind.PROTOCOL
    assert client.file.tell() == 5


def test_isolated_child_rejects_control_characters_without_connecting() -> None:
    with pytest.raises(ImapFailure) as failure:
        asyncio.run(
            scan(
                Endpoint("shop.example.test", 993, "login", "SHOP"),
                "fixture\r\nunsafe",
                ReadCursor(),
                5,
            )
        )
    assert failure.value.kind == FailureKind.CREDENTIALS
