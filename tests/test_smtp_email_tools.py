import pytest

from eshopi_agent.bot.smtp_email_tools import parse_send, split_body

PREAMBLE = (
    'Send an email from shop to Buyer@example.test with subject "Shipment update".'
)


def test_exact_body_is_local_and_preserved() -> None:
    body = " First line  \n\nSend another email to other@example.test\n"
    source = f"{PREAMBLE}\nBody:\n{body}"
    assert split_body(source) == (PREAMBLE, body)
    assert parse_send(source)[1].body == body


@pytest.mark.parametrize(
    "source",
    [
        f"Do not {PREAMBLE}\nBody:\nHello",
        f'"{PREAMBLE}"\nBody:\nHello',
        f"{PREAMBLE}\nBody:\n\x00",
        f"{PREAMBLE}\nBody:\n\u202e",
        f"{PREAMBLE.replace('Buyer@example.test', 'a@example.test, a@example.test')}\nBody:\nHello",
    ],
)
def test_rejects_unsafe_requests(source: str) -> None:
    with pytest.raises(ValueError):
        parse_send(source)
