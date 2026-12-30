"""Versioned workflow contracts, independent of transports and handlers."""

import json
import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, JsonValue, field_validator

from eshopi_agent.shared.conversation_views import Scope
from eshopi_agent.shared.delivery import MAX_ATTEMPTS, RETRY_WINDOW

MAX_OUTPUT_BYTES = 16 * 1024
SKILL_ID_PATTERN = r"^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)+$"


class ContractModel(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", allow_inf_nan=False)


class Effect(StrEnum):
    PURE = "pure"
    SCOPED_READ = "scoped_read"
    EXTERNAL_EFFECT = "external_effect"


@dataclass(frozen=True)
class Authorization:
    action: str
    target: str


@dataclass(frozen=True)
class RetryPolicy:
    max_attempts: int
    max_elapsed_seconds: int

    def __post_init__(self) -> None:
        if self.max_attempts < 1 or self.max_elapsed_seconds < 1:
            raise ValueError("Invalid skill retry policy")


@dataclass(frozen=True)
class ExecutionContext:
    scope: Scope
    run_id: UUID
    step_id: str
    attempt: int
    attempt_token: UUID
    deadline: datetime

    @property
    def logical_step(self) -> tuple[UUID, str]:
        return self.run_id, self.step_id


class Outcome(StrEnum):
    SUCCEEDED = "succeeded"
    TRANSIENT_NOT_APPLIED = "transient_not_applied"
    FAILED = "failed"
    BLOCKED = "blocked"
    UNCERTAIN = "uncertain"


@dataclass(frozen=True)
class SkillResult:
    outcome: Outcome
    output: JsonValue = None
    provider_reference: str | None = None
    retry_after_seconds: int | None = None


class EvidenceKind(StrEnum):
    APPLIED = "applied"
    PROVED_NOT_APPLIED = "proved_not_applied"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class EffectCheck:
    """Identity of the original dispatch for a read-only outcome check."""

    scope: Scope
    run_id: UUID
    step_id: str
    attempt: int
    dispatch_token: UUID
    intent_at: datetime


@dataclass(frozen=True)
class EffectEvidence:
    """Non-application requires proof that later application is also impossible."""

    kind: EvidenceKind
    output: JsonValue = None
    provider_reference: str | None = None
    retry_after_seconds: int | None = None


@dataclass(frozen=True)
class Skill:
    identifier: str
    version: int
    label: str
    inputs: type[ContractModel]
    output: type[BaseModel]
    effect: Effect
    authorization: Authorization | None
    retry: RetryPolicy

    def __post_init__(self) -> None:
        if (
            len(self.identifier) > 96
            or not re.fullmatch(SKILL_ID_PATTERN, self.identifier)
            or type(self.version) is not int
            or not 1 <= self.version <= 2**31 - 1
        ):
            raise ValueError("Invalid skill identity")
        if (self.effect is Effect.PURE) != (self.authorization is None):
            raise ValueError("Protected skills require an authorization descriptor")

    def validate_input(self, value: object) -> ContractModel:
        validated = self.inputs.model_validate(value, strict=True, extra="forbid")
        preserve_json_types(value, validated.model_dump(mode="json", by_alias=True))
        return validated

    def validate_output(self, value: object) -> JsonValue:
        validated = self.output.model_validate(value, strict=True, extra="forbid")
        result: JsonValue = validated.model_dump(
            mode="json", by_alias=True, warnings="error"
        )
        preserve_json_types(value, result)
        encoded = json.dumps(
            result,
            ensure_ascii=False,
            allow_nan=False,
            separators=(",", ":"),
        ).encode("utf-8")
        if len(encoded) > MAX_OUTPUT_BYTES:
            raise ValueError("Workflow output exceeds size limit")
        return result


def preserve_json_types(original: object, validated: object) -> None:
    """Reject scalar coercions left open by Pydantic strict mode, including int to float."""
    if type(original) is not type(validated):
        raise ValueError("Workflow contract cannot coerce JSON types")
    if isinstance(original, dict) and isinstance(validated, dict):
        for key, value in original.items():
            preserve_json_types(value, validated[key])
    elif isinstance(original, list) and isinstance(validated, list):
        for given, converted in zip(original, validated, strict=True):
            preserve_json_types(given, converted)


class SkillRegistry:
    def __init__(self, skills: Iterable[Skill]) -> None:
        self.descriptors = tuple(skills)
        self._by_version = {
            (skill.identifier, skill.version): skill for skill in self.descriptors
        }
        if len(self._by_version) != len(self.descriptors):
            raise ValueError("Duplicate workflow skill version")

    def resolve(self, identifier: str, version: int) -> Skill:
        if type(version) is not int:
            raise KeyError("Invalid workflow skill version")
        return self._by_version[identifier, version]


class InventoryInputs(ContractModel):
    pass


CountSections = dict[str, dict[str, Annotated[int, Field(ge=0)]]]
NotificationText = Annotated[str, Field(min_length=1, max_length=4000)]


class InventoryOutput(ContractModel):
    sections: CountSections


class FormatCountsInputs(ContractModel):
    title: str = Field(min_length=1, max_length=80)
    sections: CountSections


class FormatCountsOutput(ContractModel):
    text: NotificationText

    @field_validator("text")
    @classmethod
    def limit_telegram_text(cls, value: str) -> str:
        if len(value.encode("utf-16-le")) > 8000:
            raise ValueError("Notification is too long")
        return value


class NotifyInputs(FormatCountsOutput):
    pass


class NotifyOutput(ContractModel):
    delivered: Literal[True]

    @field_validator("delivered", mode="before")
    @classmethod
    def strict_acknowledgment(cls, value: object) -> object:
        if value is not True:
            raise ValueError("Expected acknowledged delivery")
        return value


# Descriptors are available to the importer and Bot without loading Worker handlers.
DELIVERY_RETRY = RetryPolicy(MAX_ATTEMPTS, int(RETRY_WINDOW.total_seconds()))
WORKFLOW_SKILLS = SkillRegistry(
    (
        Skill(
            "email.monitoring_inventory",
            1,
            "Email monitoring inventory",
            InventoryInputs,
            InventoryOutput,
            Effect.SCOPED_READ,
            Authorization("read_monitoring_inventory", "deployment_scope"),
            DELIVERY_RETRY,
        ),
        Skill(
            "reports.format_counts",
            1,
            "Format report counts",
            FormatCountsInputs,
            FormatCountsOutput,
            Effect.PURE,
            None,
            RetryPolicy(1, 5),
        ),
        Skill(
            "telegram.notify",
            1,
            "Send workflow notification",
            NotifyInputs,
            NotifyOutput,
            Effect.EXTERNAL_EFFECT,
            Authorization("send_workflow_notification", "private_chat"),
            DELIVERY_RETRY,
        ),
    )
)
