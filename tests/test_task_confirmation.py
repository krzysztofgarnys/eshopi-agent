import pytest

from eshopi_agent.bot.task_confirmation import Confirmation, Origin, PreviewReply
from eshopi_agent.bot.tools import Intent, Prepared, Scope

SCOPE = Scope(1, 2, 3)
ORIGIN = Origin(SCOPE, "telegram:3:2:4", 100)
PREPARED = Prepared(Intent("pause_task", '{"task_id":"target"}'), "Stock check")


def test_recurring_approval_binds_the_scope_and_reviewed_definition() -> None:
    confirmation = Confirmation(clock=lambda: 110)
    review = Prepared(
        Intent("resume_task", '{"task_id":"target"}'),
        "Stock check",
        "Every 2 min; count shelves",
    )
    preview = confirmation.issue(ORIGIN, review)
    assert preview is not None
    assert "Authorize recurring Telegram reminders" in preview
    assert "Every 2 min; count shelves" in preview
    assert confirmation.verify(Scope(1, 9, 3), PreviewReply(preview, 3, 9)) is None
    assert (
        confirmation.verify(
            SCOPE, PreviewReply(preview.replace("count shelves", "other text"), 3, 2)
        )
        is None
    )
    approval = confirmation.verify(SCOPE, PreviewReply(preview, 3, 2))
    assert (
        approval is not None
        and approval.scope == SCOPE
        and approval.intent == review.intent
    )
    assert confirmation.verify(SCOPE, PreviewReply(preview, 3, 2)) is None


def test_exact_proposal_is_single_use() -> None:
    confirmation = Confirmation(clock=lambda: 110)
    preview = confirmation.issue(ORIGIN, PREPARED)
    assert preview is not None
    reply = PreviewReply(preview, SCOPE.bot, SCOPE.chat)
    approve = confirmation.verify(SCOPE, reply)
    assert approve is not None
    assert approve.intent == PREPARED.intent
    assert approve.delivery_key == ORIGIN.delivery_key
    assert confirmation.verify(SCOPE, reply) is None


@pytest.mark.parametrize(
    ("scope", "author", "chat"),
    [(Scope(9, 2, 3), 3, 2), (Scope(1, 9, 3), 3, 9), (SCOPE, 9, 2), (SCOPE, 3, 9)],
)
def test_confirmation_rejects_mismatched_scope(
    scope: Scope, author: int, chat: int
) -> None:
    confirmation = Confirmation(clock=lambda: 110)
    preview = confirmation.issue(ORIGIN, PREPARED)
    assert preview is not None
    assert confirmation.verify(scope, PreviewReply(preview, author, chat)) is None


def test_preview_tampering_expiry_and_restart() -> None:
    now = 110
    confirmation = Confirmation(clock=lambda: now)
    preview = confirmation.issue(ORIGIN, PREPARED)
    assert preview is not None
    for tampered in (
        preview.replace("pause_task", "delete_task"),
        preview.replace("target", "different"),
        preview.replace("Stock check", "Another"),
        preview + " ",
        "copied fragment",
    ):
        assert confirmation.verify(SCOPE, PreviewReply(tampered, 3, 2)) is None
    assert (
        Confirmation(clock=lambda: now).verify(SCOPE, PreviewReply(preview, 3, 2))
        is None
    )
    now = 400
    assert confirmation.verify(SCOPE, PreviewReply(preview, 3, 2)) is None
    assert confirmation.issue(ORIGIN, PREPARED) is None
    assert Confirmation(clock=lambda: 99).issue(ORIGIN, PREPARED) is None
