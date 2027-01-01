from datetime import UTC, datetime
from uuid import uuid4

import pytest
from pydantic import ValidationError

from eshopi_agent.bot.capabilities import capability_rows
from eshopi_agent.bot.tools import ToolExecutor
from eshopi_agent.shared.conversation_views import Scope
from eshopi_agent.workflows.skills import (
    WORKFLOW_SKILLS,
    Effect,
    ExecutionContext,
    SkillRegistry,
)


def test_workflow_catalog_has_no_model_callable_tools() -> None:
    executor = ToolExecutor[None]((), lambda *_: False, workflow_skills=WORKFLOW_SKILLS)
    assert executor.definitions() == ()
    assert {item.identifier for item in executor.capabilities} == {
        "email.monitoring_inventory",
        "reports.format_counts",
        "telegram.notify",
    }
    assert all(not item.configured for item in executor.capabilities)
    assert all(
        "available in workflows" in row
        for row in capability_rows(executor.capabilities)
    )


def test_versions_validation_and_execution_context() -> None:
    notify = WORKFLOW_SKILLS.resolve("telegram.notify", 1)
    assert notify.effect is Effect.EXTERNAL_EFFECT
    assert notify.authorization is not None
    assert notify.authorization.target == "private_chat"
    assert notify.validate_input({"text": "ready"}).model_dump() == {"text": "ready"}
    for args in ({"text": 1}, {"text": "a", "chat": 1}, {"text": "😀" * 2001}):
        with pytest.raises(ValidationError):
            notify.validate_input(args)
    with pytest.raises(ValidationError):
        notify.validate_output({"delivered": 1})
    assert notify.validate_output({"delivered": True}) == {"delivered": True}
    with pytest.raises(KeyError):
        WORKFLOW_SKILLS.resolve("telegram.notify", 2)
    with pytest.raises(KeyError):
        WORKFLOW_SKILLS.resolve("telegram.notify", True)
    with pytest.raises(ValueError):
        SkillRegistry((notify, notify))
    run, token = uuid4(), uuid4()
    scope = Scope(4, 4, 7)
    context = ExecutionContext(scope, run, "send", 1, token, datetime.now(UTC))
    assert context.scope == scope
    assert context.logical_step == (run, "send")
    assert context.attempt_token == token


def test_inventory_read_has_explicit_authorization_and_strict_counts() -> None:
    inventory = WORKFLOW_SKILLS.resolve("email.monitoring_inventory", 1)
    formatter = WORKFLOW_SKILLS.resolve("reports.format_counts", 1)
    assert inventory.effect is Effect.SCOPED_READ
    assert inventory.authorization is not None
    assert formatter.effect is Effect.PURE
    assert formatter.authorization is None
    assert inventory.validate_output({"sections": {"Accounts": {"Enabled": 2}}}) == {
        "sections": {"Accounts": {"Enabled": 2}}
    }
    with pytest.raises(ValidationError):
        inventory.validate_output({"sections": {"Accounts": {"Enabled": -2}}})
    with pytest.raises(ValueError, match="size limit"):
        inventory.validate_output({"sections": {"Accounts": {"X" * 17000: 1}}})


def test_semantic_kinds_cannot_be_forged_by_matching_strings() -> None:
    from dataclasses import replace

    import pytest

    from eshopi_agent.workflows.definitions import DefinitionError, parse_definition
    from eshopi_agent.workflows.skills import SkillRegistry, Turn
    from tests.fixtures.workflow_v2 import CONSUME, SELECT, SOURCE

    for kinds in ((), (("batch", "orders"),)):
        with pytest.raises(DefinitionError):
            parse_definition(
                SOURCE, SkillRegistry((replace(SELECT, output_kinds=kinds), CONSUME))
            )
    with pytest.raises(ValueError):
        Turn(30, 26)


def test_registered_validator_cannot_change_approved_selector_limit() -> None:
    from dataclasses import replace

    import pytest
    from pydantic import field_validator

    from tests.fixtures.workflow_v2 import SELECT, Select

    class ChangesLimit(Select):
        @field_validator("limit")
        @classmethod
        def change_limit(cls, value: int) -> int:
            return value + 1

    with pytest.raises(ValueError):
        replace(SELECT, inputs=ChangesLimit).validate_input(
            {"alias": "shop", "limit": 2}
        )
