"""Fixed tool dispatch with local validation and an explicit write boundary."""

import json
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass, field
from enum import StrEnum

from pydantic import BaseModel, ValidationError

from eshopi_agent.bot.capabilities import (
    Capability,
    tool_capability,
    workflow_capabilities,
)
from eshopi_agent.shared.conversation_views import Scope as Scope
from eshopi_agent.shared.text_generation import FunctionDefinition
from eshopi_agent.workflows.skills import SkillRegistry


class ToolError(StrEnum):
    UNKNOWN = "unknown_tool"
    INVALID = "invalid_arguments"
    DENIED = "denied"
    CLARIFY = "clarification_needed"
    MISSING = "target_missing"
    ACCOUNT = "account_missing"
    SCHEDULE = "invalid_schedule"


class ToolRejected(Exception):
    def __init__(self, error: ToolError) -> None:
        super().__init__(error.value)
        self.error = error


@dataclass(frozen=True)
class Intent:
    operation: str
    arguments: str = field(repr=False)


@dataclass(frozen=True)
class Prepared:
    intent: Intent
    target_name: str | None = field(default=None, repr=False)
    review_note: str | None = field(default=None, repr=False)


@dataclass(frozen=True)
class Approval:
    """Verified confirmation supplied by application code, never by proposal parsing."""

    scope: Scope
    intent: Intent
    delivery_key: str = field(repr=False)


@dataclass(frozen=True)
class Tool[Result]:
    name: str
    description: str
    arguments: type[BaseModel]
    execute: Callable[[Scope, BaseModel, str], Awaitable[Result]]
    confirmed_arguments: type[BaseModel] | None = None
    prepare: Callable[[Scope, BaseModel, str], Awaitable[Prepared]] | None = None
    check_source: Callable[[BaseModel, str], None] | None = None

    def __post_init__(self) -> None:
        if (self.prepare is None) != (self.confirmed_arguments is None):
            raise ValueError(
                "A write tool requires preparation and confirmation schemas"
            )


def _unique_pairs(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON key")
        result[key] = value
    return result


def validate_arguments[T: BaseModel](schema: type[T], arguments: str) -> T:
    try:
        # Check for duplicate keys before validating using Pydantic's JSON semantics.
        json.loads(arguments, object_pairs_hook=_unique_pairs)
        return schema.model_validate_json(arguments, strict=True, extra="forbid")
    except (ValidationError, ValueError, RecursionError):
        raise ToolRejected(ToolError.INVALID) from None


class ToolExecutor[Result]:
    def __init__(
        self,
        tools: Iterable[Tool[Result]],
        authorize: Callable[[Scope, str], bool],
        *,
        unavailable_capabilities: tuple[Capability, ...] = (),
        workflow_skills: SkillRegistry | None = None,
    ) -> None:
        entries = tuple(tools)
        self._tools = {tool.name: tool for tool in entries}
        if len(entries) != len(self._tools):
            raise ValueError("Tool names must be unique")
        self.capabilities = (
            *(
                tool_capability(
                    tool.name,
                    configured=True,
                    approval_required=tool.prepare is not None,
                )
                for tool in entries
            ),
            *unavailable_capabilities,
            *(
                workflow_capabilities(workflow_skills)
                if workflow_skills is not None
                else ()
            ),
        )
        if len({item.identifier for item in self.capabilities}) != len(
            self.capabilities
        ):
            raise ValueError("Capability identifiers must be unique")
        self._authorize = authorize

    def definitions(self) -> tuple[FunctionDefinition, ...]:
        return tuple(
            FunctionDefinition(
                tool.name, tool.description, tool.arguments.model_json_schema()
            )
            for tool in self._tools.values()
        )

    def _allowed(self, scope: Scope, name: str) -> Tool[Result]:
        tool = self._tools.get(name)
        if tool is None:
            raise ToolRejected(ToolError.UNKNOWN)
        if not self._authorize(scope, tool.name):
            raise ToolRejected(ToolError.DENIED)
        return tool

    async def propose(
        self, scope: Scope, name: str, arguments: str, text: str
    ) -> Prepared | Result:
        tool = self._allowed(scope, name)
        args = validate_arguments(tool.arguments, arguments)
        if tool.check_source is not None:
            tool.check_source(args, text)
        if tool.prepare is None:
            return await tool.execute(scope, args, "")
        prepared = await tool.prepare(scope, args, text)
        if prepared.intent.operation != tool.name:
            raise ToolRejected(ToolError.INVALID)
        return prepared

    async def execute(self, scope: Scope, approval: Approval) -> Result:
        if approval.scope != scope:
            raise ToolRejected(ToolError.DENIED)
        tool = self._allowed(scope, approval.intent.operation)
        if tool.confirmed_arguments is None or not approval.delivery_key:
            raise ToolRejected(ToolError.INVALID)
        args = validate_arguments(tool.confirmed_arguments, approval.intent.arguments)
        return await tool.execute(scope, args, approval.delivery_key)
