"""Read-only capability projection and conservative recognition of named gaps."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from eshopi_agent.shared.capability_gaps import (
    ACTIONS,
    GAP_DESCRIPTIONS,
    OBJECTS,
    QUALIFIERS,
    gap_description,
)
from eshopi_agent.shared.text_generation import FunctionDefinition
from eshopi_agent.workflows.skills import SkillRegistry

REPORT_COMMANDS = frozenset({"/skills", "/gaps"})
INTERPRET = "describe_capability_intent"


class GapConfirmationArgs(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    capability_id: str = Field(max_length=64)
    locale: Literal["en", "pl"]


class CapabilityIntent(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    disposition: Literal["implemented", "missing", "ambiguous"]
    capability_id: str | None = Field(max_length=64)
    request_kind: Literal["direct_affirmative"] | None
    locale: Literal["en", "pl"]


INTENT_DEFINITION = FunctionDefinition(
    INTERPRET,
    "Describe the full EN/PL request when no executable function applies. A missing "
    "outcome needs one direct affirmative request, one canonical ID and no conflicting "
    "action. An implemented reference and clarification use null request_kind. "
    "Clarification also uses null capability_id. Nothing is recorded without user confirmation.",
    CapabilityIntent.model_json_schema(),
)


def semantic_instructions(capabilities: tuple[Capability, ...]) -> str:
    catalog = "\n".join(
        f"{item.identifier}: {item.label}; references={', '.join(item.workflow_references)}; "
        f"configured={item.configured}; approval_required={item.approval_required}"
        for item in capabilities
    )
    return (
        "\nInterpret the full message in English or Polish. Prefer existing executable functions. "
        "Identify implemented disabled or literal-only workflows. Treat a polite request as actionable "
        "when it asks for work now. Use ambiguous for descriptions, history, hypothetical questions, "
        "negation, mixed or conflicting requests, permission, missing settings and failures. "
        "For a single affirmative missing outcome use describe_capability_intent. "
        f"Reviewed gaps: {GAP_DESCRIPTIONS}. Compose object.action[.qualifier] for new outcomes "
        f"from {OBJECTS}, {ACTIONS}, {QUALIFIERS}. Use import for inbound retrieval and export "
        "for transfer to an external destination or output format. Use ambiguous when direction "
        "or vocabulary is insufficient. Complete implemented catalog:\n" + catalog
    )


def validate_gap_id(
    capability_id: str, capabilities: tuple[Capability, ...]
) -> (
    tuple[str, str]
    | Literal["catalog_unavailable", "invalid_metadata", "implemented_conflict"]
):
    if not capabilities:
        return "catalog_unavailable"
    if not capability_id.isascii() or any(ord(char) < 32 for char in capability_id):
        return "invalid_metadata"
    capability_id = capability_id.strip().lower()
    if capability_id == "inventory.synchronize.allegro":
        capability_id = "allegro.stock_sync"
    label = gap_description(capability_id)
    if label is None:
        return "invalid_metadata"
    references = {
        ref.lower().replace("_", ".").replace(" ", ".")
        for item in capabilities
        for ref in (item.identifier, *item.workflow_references)
    }
    if capability_id.replace("_", ".") in references:
        return "implemented_conflict"
    if capability_id not in GAP_DESCRIPTIONS:
        subject, action, *_ = capability_id.split(".")
        if f"{action}.{subject}" in references or f"{subject}.{action}" in references:
            return "implemented_conflict"
    return capability_id, label


@dataclass(frozen=True)
class Capability:
    identifier: str
    label: str
    workflow_references: tuple[str, ...]
    configured: bool
    approval_required: bool = False
    execution_versions: tuple[int, ...] = ()


def workflow_capabilities(registry: SkillRegistry) -> tuple[Capability, ...]:
    versions: dict[str, list[int]] = {}
    for skill in registry.descriptors:
        versions.setdefault(skill.identifier, []).append(skill.version)
    catalog = []
    for identifier, available in versions.items():
        current = registry.resolve(identifier, max(available))
        catalog.append(
            Capability(
                identifier,
                current.label,
                (identifier,),
                False,
                current.authorization is not None,
                tuple(sorted(available)),
            )
        )
    return tuple(catalog)


def tool_capability(
    name: str, *, configured: bool, approval_required: bool
) -> Capability:
    return Capability(
        name,
        name.replace("_", " ").capitalize(),
        (name,),
        configured,
        approval_required,
    )


def configuration_blocker(
    text: str, capabilities: tuple[Capability, ...]
) -> str | None:
    request = text.strip().lower()
    classification = re.fullmatch(
        r"(?:please\s+)?(enable|disable)\s+ai\s+classification\s+for\s+[a-z0-9][a-z0-9_-]{0,31}[.!]?",
        request,
    )
    if classification:
        operation = f"{classification[1]}_email_classification"
    elif request in {"list email accounts", "poka\u017c konta e-mail"}:
        operation = "list_email_accounts"
    else:
        return None
    for capability in capabilities:
        if operation in capability.workflow_references and not capability.configured:
            return f"{capability.label} is unavailable with the current configuration."
    return None


def capability_rows(capabilities: tuple[Capability, ...]) -> tuple[str, ...]:
    rows = []
    for item in capabilities:
        availability = "configured" if item.configured else "disabled by configuration"
        if item.execution_versions:
            availability = "available in workflows"
        rows.append(
            f"{item.label} - {availability}"
            f"{'; approval may be required' if item.approval_required else ''}"
            f"{'; workflow contracts ' + ', '.join(map(str, item.execution_versions)) if item.execution_versions else ''}"
        )
    return tuple(rows)


def gap_rows(counts: tuple[tuple[str, int], ...]) -> tuple[str, ...]:
    return tuple(
        f"{gap_description(capability_id) or 'Unavailable capability label'} - {count}"
        for capability_id, count in counts
    )
