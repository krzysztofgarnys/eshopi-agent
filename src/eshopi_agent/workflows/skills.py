"""Versioned workflow contracts, independent of transports and handlers."""

import json
import re
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import TYPE_CHECKING, Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, JsonValue, field_validator

from eshopi_agent.shared.conversation_views import Scope
from eshopi_agent.shared.delivery import MAX_ATTEMPTS, RETRY_WINDOW

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

MAX_OUTPUT_BYTES = 16 * 1024
SKILL_ID_PATTERN = r"^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)+$"


class ContractModel(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", allow_inf_nan=False)


class Effect(StrEnum):
    ITEM_MANAGED = "item_managed"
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
    approved_targets: tuple["Permission", ...] = ()
    reporting_window: "ReportingWindow | None" = None

    def remaining_work(
        self, now: datetime, *deadlines: datetime, elapsed: float = 0
    ) -> float:
        """Reserve local settlement time inside every applicable lease."""
        return max(
            0.0,
            (min((self.deadline, *deadlines)) - now).total_seconds()
            - 5
            - max(0.0, elapsed),
        )

    @property
    def logical_step(self) -> tuple[UUID, str]:
        return self.run_id, self.step_id


class Outcome(StrEnum):
    CHECKPOINTED = "checkpointed"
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


class Resource(ContractModel):
    id: UUID
    generation: int = Field(ge=1)
    grant: UUID


class Permission(ContractModel):
    action: str
    alias: str
    resource: Resource


class ReportingWindow(ContractModel):
    zone: str
    start: datetime
    end: datetime


type ResourceResolver = Callable[
    [AsyncSession, Scope, str, str, bool], Awaitable[Resource | None]
]
# True permits a bounded retry. Only verified new durable progress is a checkpoint.
type ItemRecovery = Callable[
    [AsyncSession, ExecutionContext], Awaitable[bool | Literal[Outcome.CHECKPOINTED]]
]


@dataclass(frozen=True)
class ParameterRule:
    name: str
    purpose: Literal["scalar", "resource", "timezone", "choice"]
    choices: tuple[str, ...] = ()


@dataclass(frozen=True)
class Selector:
    purpose: str
    limit_input: str


@dataclass(frozen=True)
class Turn:
    lease_seconds: int
    work_seconds: int
    minimum_seconds: int = 0

    def __post_init__(self) -> None:
        if (
            type(self.lease_seconds) is not int
            or type(self.work_seconds) is not int
            or type(self.minimum_seconds) is not int
            or not 0 <= self.minimum_seconds <= self.work_seconds
            or not 0 < self.work_seconds <= self.lease_seconds - 5
        ):
            raise ValueError("Invalid turn budget")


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
    parameters: tuple[ParameterRule, ...] = ()
    input_kinds: tuple[tuple[str, str], ...] = ()
    output_kinds: tuple[tuple[str, str], ...] = ()
    target_input: str | None = None
    additional_actions: tuple[str, ...] = ()
    selector: Selector | None = None
    turn: Turn | None = None
    reporting_input: str | None = None
    recurring_consent: str | None = None
    recover_items: ItemRecovery | None = None

    @property
    def authorizations(self) -> tuple[Authorization, ...]:
        if self.authorization is None:
            return ()
        return (
            self.authorization,
            *(
                Authorization(action, self.authorization.target)
                for action in self.additional_actions
            ),
        )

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

        if (self.effect is Effect.ITEM_MANAGED) != (self.turn is not None):
            raise ValueError("Item-managed skills require bounded turns")
        fields = self.inputs.model_fields
        if self.selector:
            limit = fields[self.selector.limit_input]
            if (
                not self.selector.purpose
                or not limit.is_required()
                or limit.annotation is not int
            ):
                raise ValueError("Selectors require an integer limit")
        if self.target_input and (
            self.target_input not in fields
            or not self.authorization
            or self.authorization.target != "resource"
        ):
            raise ValueError("Invalid resource target")
        if self.recurring_consent is not None and (
            not self.target_input
            or not re.fullmatch(r"[a-z][a-z0-9_]*", self.recurring_consent)
        ):
            raise ValueError("Recurring consent requires a resource")
        if self.reporting_input and not any(
            rule.name == self.reporting_input and rule.purpose == "timezone"
            for rule in self.parameters
        ):
            raise ValueError("Reporting requires a registered timezone")
        if len({r.name for r in self.parameters}) != len(self.parameters):
            raise ValueError("Duplicate parameter purpose")
        for rule in self.parameters:
            if rule.purpose not in ("scalar", "resource", "timezone", "choice") or (
                rule.purpose == "choice" and not rule.choices
            ):
                raise ValueError("Unreviewed parameter purpose")
            if rule.name not in fields or (
                rule.purpose == "resource" and rule.name != self.target_input
            ):
                raise ValueError("Invalid parameter purpose")

    def validate_input(self, value: object) -> ContractModel:
        validated = self.inputs.model_validate(value, strict=True, extra="forbid")
        assembled = validated.model_dump(mode="json", by_alias=True)
        preserve_json_types(value, assembled)
        # A validator must not silently change a reviewed resource or selection budget.
        pinned = {rule.name for rule in self.parameters}
        if self.selector:
            pinned.add(self.selector.limit_input)
        if self.target_input:
            pinned.add(self.target_input)
        if isinstance(value, dict) and any(
            getattr(validated, name) != value[name] or assembled[name] != value[name]
            for name in pinned
            if name in value
        ):
            raise ValueError("Approved input changed")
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
    def __init__(
        self,
        skills: Iterable[Skill],
        *,
        resolve_resource: ResourceResolver | None = None,
    ) -> None:
        self.resolve_resource = resolve_resource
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
