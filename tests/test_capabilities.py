from typing import cast
from unittest.mock import AsyncMock

import pytest

from eshopi_agent.bot.capabilities import tool_capability
from eshopi_agent.bot.task_tools import registry
from eshopi_agent.bot.tools import ToolExecutor
from eshopi_agent.persistence.tasks.task_commands import PostgresTaskStore
from eshopi_agent.shared.tasks import TaskStore


def test_catalog_projects_existing_tools_without_enabling_disabled_tools() -> None:
    store = cast(TaskStore, AsyncMock(spec=PostgresTaskStore))
    disabled = registry(store, lambda scope, operation: True)
    enabled = registry(
        store, lambda scope, operation: True, classification_enabled=True
    )
    by_name = {item.identifier: item for item in disabled.capabilities}
    active = {definition.name for definition in disabled.definitions()}
    assert active == {item.identifier for item in by_name.values() if item.configured}
    assert by_name["create_task"].approval_required
    assert not by_name["list_email_accounts"].approval_required
    assert not by_name["enable_email_classification"].configured
    assert not by_name["send_email"].configured
    assert {definition.name for definition in enabled.definitions()} - active == {
        "enable_email_classification"
    }


def test_duplicate_capability_identifiers_are_rejected() -> None:
    capability = tool_capability(
        "list_tasks", configured=False, approval_required=False
    )
    with pytest.raises(ValueError, match="identifiers must be unique"):
        ToolExecutor[None](
            (),
            lambda scope, operation: True,
            unavailable_capabilities=(capability, capability),
        )
