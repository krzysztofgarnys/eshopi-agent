"""Compile approved values and protected dependencies from the pinned graph."""

import re
from collections.abc import Sequence
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import JsonValue, TypeAdapter
from sqlalchemy.ext.asyncio import AsyncSession

from eshopi_agent.shared.conversation_views import Scope
from eshopi_agent.shared.scheduling import safe_schedule_text
from eshopi_agent.workflows.definitions import (
    LiteralBinding,
    ParameterBinding,
    ReferenceBinding,
    WorkflowDefinition,
    validate_safe_values,
)
from eshopi_agent.workflows.skills import Permission, ReportingWindow, SkillRegistry

type Values = dict[str, JsonValue]
type Dependencies = dict[str, set[tuple[str, str]]]


def parse_assignments(definition: WorkflowDefinition, tokens: Sequence[str]) -> Values:
    values: Values = {}
    for token in tokens:
        key, sep, raw = token.partition("=")
        if (
            key in values
            or not sep
            or not raw
            or any(c in raw for c in "\"'=")
            or any(c.isspace() for c in raw)
        ):
            raise ValueError("Invalid assignment")
        declaration = definition.parameters[key]
        if declaration.type == "integer":
            if not re.fullmatch(r"-?(0|[1-9][0-9]*)", raw):
                raise ValueError("Invalid integer")
            values[key] = int(raw)
        elif declaration.type == "boolean":
            if raw not in ("true", "false"):
                raise ValueError("Invalid boolean")
            values[key] = raw == "true"
        else:
            values[key] = raw
    return values


def effective_values(definition: WorkflowDefinition, supplied: Values) -> Values:
    if supplied.keys() - definition.parameters.keys():
        raise ValueError("Unknown parameter")
    values: Values = {}
    for name, declaration in definition.parameters.items():
        if name in supplied:
            values[name] = declaration.validate_value(supplied[name])
        elif declaration.default is not None:
            values[name] = declaration.default
        elif declaration.required:
            raise ValueError("Missing parameter")
    validate_safe_values(values, ())
    return values


def bound_inputs(
    definition: WorkflowDefinition,
    position: int,
    values: Values,
    outputs: Values | None = None,
) -> Values:
    inputs: Values = {}
    for name, binding in definition.steps[position - 1].inputs.items():
        if isinstance(binding, LiteralBinding):
            inputs[name] = binding.literal
        elif isinstance(binding, ParameterBinding):
            if binding.parameter in values:
                inputs[name] = values[binding.parameter]
        elif outputs is not None:
            value = outputs[binding.source.step]
            for field in binding.source.path:
                if not isinstance(value, dict):
                    raise ValueError("Invalid output path")
                value = value[field]
            inputs[name] = value
    return inputs


def _zone(value: JsonValue) -> str:
    if not isinstance(value, str) or not safe_schedule_text(value):
        raise ValueError("Invalid timezone")
    try:
        ZoneInfo(value)
    except ZoneInfoNotFoundError:
        raise ValueError("Invalid timezone") from None
    return value


def approval_graph(
    definition: WorkflowDefinition,
    registry: SkillRegistry,
    values: Values,
    calendar_zone: str | None = None,
    explicit: Values | None = None,
) -> tuple[Dependencies, dict[str, str]]:
    """Compile the same graph for a preview, admission, handoff and every turn."""
    if effective_values(definition, values) != values:
        raise ValueError("Incomplete snapshot")
    dependencies: Dependencies = {}
    zones: dict[str, str] = {}
    limits: dict[str, int] = {}
    for position, step in enumerate(definition.steps, 1):
        skill = registry.resolve(step.skill, step.contract_version)
        inputs = bound_inputs(definition, position, values)
        inherited = dependencies[step.id] = set()
        for binding in step.inputs.values():
            if isinstance(binding, ReferenceBinding):
                inherited.update(dependencies[binding.source.step])
        for rule in skill.parameters:
            if rule.name not in inputs:
                continue
            value = inputs[rule.name]
            if rule.purpose == "timezone":
                _zone(value)
            if rule.purpose == "choice" and value not in rule.choices:
                raise ValueError("Invalid choice")
        for name, value in inputs.items():
            field = skill.inputs.model_fields[name]
            TypeAdapter[object](field.rebuild_annotation()).validate_python(
                value, strict=True
            )
        if not any(isinstance(v, ReferenceBinding) for v in step.inputs.values()):
            skill.validate_input(inputs)
        if skill.target_input:
            target = step.inputs[skill.target_input]
            if isinstance(target, ReferenceBinding):
                aliases = {alias for _, alias in dependencies[target.source.step]}
                if len(aliases) != 1:
                    raise ValueError("Unresolved target")
                alias = aliases.pop()
            else:
                raw_alias = inputs.get(skill.target_input)
                if not isinstance(raw_alias, str):
                    raise ValueError("Invalid alias")
                alias = raw_alias
                if not alias or not safe_schedule_text(alias):
                    raise ValueError("Invalid alias")
            inherited.update((auth.action, alias) for auth in skill.authorizations)
        elif skill.authorization and skill.authorization.target == "resource":
            raise ValueError("Missing target")
        if skill.selector:
            selector = skill.selector
            limit = inputs.get(selector.limit_input)
            if (
                type(limit) is not int
                or limits.setdefault(selector.purpose, limit) != limit
            ):
                raise ValueError("Incompatible selection limits")
        if skill.reporting_input:
            timezone = _zone(inputs[skill.reporting_input])
            source = step.inputs[skill.reporting_input]
            if (
                calendar_zone
                and isinstance(source, ParameterBinding)
                and source.parameter in (explicit or {})
            ):
                raise ValueError("Calendar zone already fixed")
            zones[step.id] = _zone(calendar_zone) if calendar_zone else timezone
    return dependencies, zones


async def resolve_targets(
    session: AsyncSession,
    scope: Scope,
    registry: SkillRegistry,
    dependencies: Dependencies,
    *,
    lock: bool,
) -> Values:
    resolved: dict[tuple[str, str], JsonValue] = {}
    for action, alias in sorted(
        {pair for keys in dependencies.values() for pair in keys}
    ):
        resolver = registry.resolve_resource
        if resolver is None:
            raise ValueError("Unavailable authority")
        resource = await resolver(session, scope, action, alias, lock)
        if resource is None:
            raise ValueError("Unavailable resource")
        resolved[action, alias] = Permission(
            action=action, alias=alias, resource=resource
        ).model_dump(mode="json")
    return {
        step: [resolved[key] for key in sorted(keys)]
        for step, keys in dependencies.items()
        if keys
    }


def consent_grants(
    definition: WorkflowDefinition, registry: SkillRegistry, targets: Values
) -> Values:
    """Group only grants reviewed together for one capability and resource generation."""
    groups: dict[str, list[JsonValue]] = {}
    for step in definition.steps:
        skill = registry.resolve(step.skill, step.contract_version)
        purpose = skill.recurring_consent
        if not purpose:
            continue
        required = {auth.action for auth in skill.authorizations}
        permissions = [
            p for p in pinned_permissions(targets, step.id) if p.action in required
        ]
        identities = {
            (p.alias, p.resource.id, p.resource.generation) for p in permissions
        }
        grants: Values = {p.action: str(p.resource.grant) for p in permissions}
        if (
            len(identities) != 1
            or len(grants) != len(permissions)
            or grants.keys() != required
        ):
            raise ValueError("Ambiguous consent grants")
        group = groups.setdefault(purpose, [])
        if grants not in group:
            group.append(grants)
    return dict(groups)


def approved_snapshot(
    definition: WorkflowDefinition, registry: SkillRegistry, steps: Values
) -> Values:
    groups = consent_grants(definition, registry, steps)
    # A YAML step can have the same name as a purpose. Preserve the original
    # flat format for graphs without a purpose-specific consent collection.
    return {"$steps": steps, **groups} if groups else steps


def pinned_permissions(targets: Values, step: str) -> tuple[Permission, ...]:
    steps = targets.get("$steps", targets)
    if not isinstance(steps, dict):
        raise ValueError("Invalid permission snapshot")
    return tuple(
        TypeAdapter(list[Permission]).validate_python(steps.get(step, []), strict=False)
    )


def reporting_windows(zones: dict[str, str], instant: datetime) -> Values:
    windows: Values = {}
    for step, zone in zones.items():
        tz = ZoneInfo(zone)
        date = instant.astimezone(tz).date()
        window = ReportingWindow(
            zone=zone,
            start=datetime.combine(date - timedelta(days=1), time.min, tz),
            end=datetime.combine(date, time.min, tz),
        )
        windows[step] = window.model_dump(mode="json")
    return windows
