"""Trusted scope and signed arguments for a single manual workflow run."""

import re
from typing import Literal
from uuid import UUID

from pydantic import Field, JsonValue

from eshopi_agent.shared.conversation_views import Scope
from eshopi_agent.workflows.definitions import Identifier, WorkflowDefinition
from eshopi_agent.workflows.skills import ContractModel, SkillRegistry

RUN_WORKFLOW = "run_workflow"


class ApprovedAction(ContractModel):
    action: str = Field(pattern=r"^[a-z][a-z0-9_]*$", max_length=64)
    target: Literal["deployment_scope", "private_chat", "resource"]
    effect: Literal["scoped_read", "external_effect", "item_managed"]


class StartRequest(ContractModel):
    definition_id: UUID
    revision_id: UUID
    slug: Identifier
    revision: int = Field(ge=1, le=2**31 - 1)
    actions: list[ApprovedAction] = Field(max_length=32)
    effective_parameters: dict[str, JsonValue] = Field(default_factory=dict)
    approved_targets: dict[str, JsonValue] = Field(default_factory=dict)
    reporting_zones: dict[str, str] = Field(default_factory=dict)
    parameterized: bool = False
    purposes: list[str] = Field(default_factory=list)
    recurring_consents: list[str] = Field(default_factory=list)

    def review_note(self) -> str:
        note = ""
        if self.reporting_zones:
            note += (
                " Previous local calendar day in "
                + ", ".join(sorted(set(self.reporting_zones.values())))
                + "."
            )
        if self.recurring_consents:
            note += " Authorize recurring " + ", ".join(self.recurring_consents) + "."
        elif "$steps" in self.approved_targets:
            purposes = sorted(self.approved_targets.keys() - {"$steps"})
            note += " Authorize " + ", ".join(purposes) + " for this run only."
        return note


def private_scope(scope: Scope) -> bool:
    return (
        all(type(value) is int for value in (scope.actor, scope.chat, scope.bot))
        and 0 < scope.actor <= 2**63 - 1
        and scope.chat == scope.actor
        and 0 < scope.bot <= 2**63 - 1
    )


def original_delivery(scope: Scope, key: str) -> bool:
    prefix = f"telegram:{scope.bot}:{scope.chat}:"
    message = key.removeprefix(prefix)
    return (
        key.startswith(prefix)
        and re.fullmatch(r"[1-9][0-9]{0,18}", message) is not None
        and int(message) <= 2**63 - 1
    )


def review_actions(
    definition: WorkflowDefinition, registry: SkillRegistry
) -> list[ApprovedAction]:
    targets = set()
    for step in definition.steps:
        skill = registry.resolve(step.skill, step.contract_version)
        for authorization in skill.authorizations:
            targets.add(
                (
                    authorization.action,
                    authorization.target,
                    skill.effect.value,
                )
            )
    return [
        ApprovedAction.model_validate(
            {"action": action, "target": target, "effect": effect}
        )
        for action, target, effect in sorted(targets)
    ]
