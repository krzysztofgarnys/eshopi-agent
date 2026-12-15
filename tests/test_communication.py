import pytest

from eshopi_agent.bot.communication import is_authorized, reply_for


@pytest.mark.parametrize(
    ("sender", "private", "expected"),
    [(42, True, True), (99, True, False), (42, False, False), (None, True, False)],
)
def test_private_numeric_identity(
    sender: int | None, private: bool, expected: bool
) -> None:
    assert is_authorized(42, sender, private) is expected


def test_responses_are_fixed() -> None:
    assert reply_for("start") == "eshopi-agent is ready."
    assert reply_for("text") == "Message received."


def test_boolean_and_nonpositive_ids_are_denied() -> None:
    assert not is_authorized(1, True, True)
    assert not is_authorized(0, 0, True)
