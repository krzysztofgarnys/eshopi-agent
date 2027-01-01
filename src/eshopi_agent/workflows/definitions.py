"""Parse and validate bounded workflow YAML before opening a database transaction."""

import json
import math
import re
from typing import Annotated, Any, Literal, Self

from pydantic import (
    Field,
    JsonValue,
    PrivateAttr,
    TypeAdapter,
    ValidationError,
    model_validator,
)

from eshopi_agent.workflows.skills import (
    SKILL_ID_PATTERN,
    WORKFLOW_SKILLS,
    ContractModel,
    ParameterRule,
    Skill,
    SkillRegistry,
    preserve_json_types,
)

MAX_SOURCE_BYTES = 64 * 1024
MAX_DEPTH = 16
MAX_NODES = 4096
Identifier = Annotated[str, Field(pattern=r"^[a-z][a-z0-9-]*$", max_length=64)]
SkillIdentifier = Annotated[str, Field(pattern=SKILL_ID_PATTERN, max_length=96)]


class DefinitionError(ValueError):
    def __init__(
        self, code: str, position: int | None = None, *, section: str = ""
    ) -> None:
        location = f" at step {position}" if position is not None else section
        super().__init__(f"Workflow import rejected{location} ({code}).")
        self.code = code


def _load_yaml(source: bytes) -> object:
    """Load PyYAML only when importing a source document."""
    import yaml  # type: ignore[import-untyped]
    from yaml.events import (  # type: ignore[import-untyped]
        AliasEvent,
        MappingStartEvent,
        SequenceStartEvent,
    )

    class _WorkflowLoader(yaml.SafeLoader):  # type: ignore[misc]
        # Define a small implicit scalar grammar. All other plain scalars are strings.
        yaml_implicit_resolvers: dict[str, list[tuple[str, re.Pattern[str]]]] = {}

        def __init__(self, source: str) -> None:
            super().__init__(source)
            self.depth = 0
            self.nodes = 0

        def compose_node(self, parent: object, index: object) -> Any:
            event = self.peek_event()
            if (
                isinstance(event, AliasEvent)
                or event.anchor is not None
                or event.tag is not None
            ):
                raise DefinitionError("forbidden_yaml_feature")
            is_collection = isinstance(event, (MappingStartEvent, SequenceStartEvent))
            self.depth += int(is_collection)
            self.nodes += 1
            if self.depth > MAX_DEPTH or self.nodes > MAX_NODES:
                raise DefinitionError("resource_limit")
            node = super().compose_node(parent, index)
            self.depth -= int(is_collection)
            return node

        def process_directives(self) -> Any:
            version, tags = super().process_directives()
            if version is not None or tags:
                raise DefinitionError("forbidden_yaml_feature")
            return version, tags

        def construct_mapping(self, node: Any, deep: bool = False) -> dict[str, object]:
            result: dict[str, object] = {}
            for key_node, value_node in node.value:
                key = self.construct_object(key_node)
                if not isinstance(key, str) or key == "<<" or key in result:
                    raise DefinitionError("invalid_mapping_key")
                result[key] = self.construct_object(value_node, deep=deep)
            return result

    for tag, pattern, starts in (
        ("null", r"^null$", "n"),
        ("bool", r"^(true|false)$", "tf"),
        ("int", r"^-?(0|[1-9][0-9]*)$", "-0123456789"),
        (
            "float",
            r"^-?(0|[1-9][0-9]*)(\.[0-9]+([eE][+-]?[0-9]+)?|[eE][+-]?[0-9]+)$",
            "-0123456789",
        ),
        ("float", r"^(?i:[+-]?\.inf|\.nan)$", "+-."),
    ):
        _WorkflowLoader.add_implicit_resolver(
            f"tag:yaml.org,2002:{tag}", re.compile(pattern), list(starts)
        )

    try:
        return yaml.load(source.decode("utf-8"), Loader=_WorkflowLoader)
    except yaml.YAMLError:
        raise DefinitionError("invalid_yaml_or_schema") from None


class WorkflowMetadata(ContractModel):
    id: Identifier
    name: str = Field(min_length=1, max_length=80, pattern=r"\S")
    description: str | None = Field(default=None, max_length=400)


class LiteralBinding(ContractModel):
    literal: JsonValue


class OutputReference(ContractModel):
    step: Identifier
    path: list[str] = Field(min_length=1, max_length=MAX_DEPTH)


class ReferenceBinding(ContractModel):
    source: OutputReference = Field(alias="from")


ParameterName = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]*$")]
type Scalar = str | int | bool


class Parameter(ContractModel):
    type: Literal["integer", "string", "boolean"]
    required: bool
    default: Scalar | None = None
    minimum: int | None = None
    maximum: int | None = None
    min_length: int | None = Field(default=None, ge=0)
    max_length: int | None = Field(default=None, ge=0)
    enum: list[Scalar] | None = Field(default=None, min_length=1)

    @model_validator(mode="after")
    def check_declaration(self) -> Self:
        if any(getattr(self, key) is None for key in self.model_fields_set):
            raise ValueError("Null parameter field")
        if self.required and self.default is not None:
            raise ValueError("Required parameter with default")
        for kind, lo, hi in (
            ("integer", self.minimum, self.maximum),
            ("string", self.min_length, self.max_length),
        ):
            if (self.type != kind and (lo is not None or hi is not None)) or (
                lo is not None and hi is not None and lo > hi
            ):
                raise ValueError("Invalid parameter bounds")
        if self.enum:
            if len(set(self.enum)) != len(self.enum):
                raise ValueError("Duplicate enum")
            for value in self.enum:
                self.validate_value(value)
        if self.default is not None:
            self.validate_value(self.default)
        return self

    def validate_value(self, value: object) -> Scalar:
        if type(value) is not {"integer": int, "string": str, "boolean": bool}[
            self.type
        ] or not isinstance(value, (int, str)):
            raise ValueError("Wrong parameter type")
        if isinstance(value, str):
            if (
                not value
                or len(value) < (self.min_length or 0)
                or (self.max_length is not None and len(value) > self.max_length)
            ):
                raise ValueError("Invalid parameter length")
        elif (self.minimum is not None and value < self.minimum) or (
            self.maximum is not None and value > self.maximum
        ):
            raise ValueError("Invalid parameter range")
        if self.enum and value not in self.enum:
            raise ValueError("Invalid choice")
        return value

    def check_destination(
        self, rule: ParameterRule, shape: dict[str, Any], required: bool
    ) -> None:
        if required and not self.required and self.default is None:
            raise ValueError("Optional parameter cannot satisfy required input")
        if shape.get("type") != self.type:
            raise ValueError("Invalid parameter type")
        if (rule.purpose == "scalar") != (self.type in ("integer", "boolean")):
            raise ValueError("Invalid parameter purpose")
        if self.type == "string" and self.max_length == 0:
            raise ValueError("Empty string parameter")
        if self.enum is not None:
            return  # Each member is checked by the actual field adapter.
        if rule.purpose == "choice" or "enum" in shape or "const" in shape:
            raise ValueError("Unproven choice")
        for key, bound in (
            ("minimum", self.minimum),
            ("maximum", self.maximum),
            ("minLength", self.min_length),
            ("maxLength", self.max_length),
        ):
            if key in shape and (
                bound is None
                or (bound < shape[key] if key.startswith("min") else bound > shape[key])
            ):
                raise ValueError("Parameter outside input bounds")
        if shape.keys() - {"type", "minimum", "maximum", "minLength", "maxLength"}:
            raise ValueError("Unproven constraint")


class ParameterBinding(ContractModel):
    parameter: ParameterName


class DefinitionStep(ContractModel):
    id: Identifier
    skill: SkillIdentifier
    contract_version: int = Field(ge=1, le=2**31 - 1)
    inputs: dict[str, LiteralBinding | ReferenceBinding | ParameterBinding]


class WorkflowDefinition(ContractModel):
    format_version: Literal[1, 2]
    parameters: dict[ParameterName, Parameter] = Field(default_factory=dict)
    _registry: SkillRegistry = PrivateAttr(default=WORKFLOW_SKILLS)

    @model_validator(mode="before")
    @classmethod
    def check_version(cls, data: Any) -> Any:
        if (
            not isinstance(data, dict)
            or type(data.get("format_version")) is not int
            or (data["format_version"] == 1 and "parameters" in data)
        ):
            raise ValueError("Invalid version")
        return data

    def revalidate(self) -> "WorkflowDefinition":
        return validate_document(self.normalized(), self._registry)

    workflow: WorkflowMetadata
    steps: list[DefinitionStep] = Field(min_length=1, max_length=32)

    def normalized(self) -> dict[str, JsonValue]:
        document = self.model_dump(mode="json", by_alias=True, exclude_unset=True)
        if self.workflow.description is None:
            document["workflow"].pop("description", None)
        return document

    def canonical_bytes(self) -> bytes:
        return json.dumps(
            self.normalized(),
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        ).encode("utf-8")


def validate_safe_values(value: object, protected: tuple[str, ...]) -> None:
    if isinstance(value, str):
        if "\x00" in value or any(0xD800 <= ord(char) <= 0xDFFF for char in value):
            raise DefinitionError("invalid_text")
        if any(
            secret and (secret == value or len(secret) >= 8 and secret in value)
            for secret in protected
        ):
            raise DefinitionError("protected_value")
    elif isinstance(value, float) and not math.isfinite(value):
        raise DefinitionError("invalid_number")
    elif isinstance(value, list):
        for item in value:
            validate_safe_values(item, protected)
    elif isinstance(value, dict):
        for key, item in value.items():
            validate_safe_values(key, protected)
            validate_safe_values(item, protected)


def _schema_node(node: dict[str, Any], document: dict[str, Any]) -> dict[str, Any]:
    ref = node.get("$ref")
    if ref is None:
        return node
    resolved: dict[str, Any] = document["$defs"][ref.removeprefix("#/$defs/")]
    return {**resolved, **{key: item for key, item in node.items() if key != "$ref"}}


def _contract_shape(value: Any, document: dict[str, Any]) -> Any:
    if isinstance(value, dict):
        node = _schema_node(value, document)
        result: dict[str, Any] = {}
        for key, item in node.items():
            if key in {"title", "description", "examples", "default", "$defs"}:
                continue
            if key in {"properties", "patternProperties"}:
                result[key] = {
                    name: _contract_shape(field, document)
                    for name, field in item.items()
                }
            elif key == "required":
                result[key] = sorted(item)
            else:
                result[key] = _contract_shape(item, document)
        return result
    if isinstance(value, list):
        return [_contract_shape(item, document) for item in value]
    return value


def _reference_shape(reference: OutputReference, source: dict[str, Any]) -> Any:
    node = source
    for field in reference.path:
        node = _schema_node(node, source)
        if field not in node.get("required", ()):
            raise ValueError("Reference must select a required field")
        node = node["properties"][field]
    return _contract_shape(node, source)


def _check_intersection(domains: list[dict[str, Any]]) -> None:
    lower = max((d["minimum"] for d in domains if "minimum" in d), default=None)
    upper = min((d["maximum"] for d in domains if "maximum" in d), default=None)
    enums = [set(d["enum"]) for d in domains if "enum" in d]
    if (lower is not None and upper is not None and lower > upper) or (
        enums
        and not any(
            (lower is None or value >= lower) and (upper is None or value <= upper)
            for value in set.intersection(*enums)
        )
    ):
        raise ValueError("Incompatible selector limits")


def _validate_steps(definition: WorkflowDefinition, registry: SkillRegistry) -> None:
    used: set[str] = set()
    selectors: dict[str, list[dict[str, Any]]] = {}
    producers: dict[str, Skill] = {}
    previous_outputs: dict[str, dict[str, Any]] = {}
    for position, step in enumerate(definition.steps, start=1):
        try:
            skill = registry.resolve(step.skill, step.contract_version)
        except KeyError:
            raise DefinitionError("unknown_skill_version", position) from None
        if step.id in previous_outputs:
            raise DefinitionError("duplicate_step", position)
        fields = skill.inputs.model_fields
        if step.inputs.keys() - fields.keys() or any(
            field.is_required() and name not in step.inputs
            for name, field in fields.items()
        ):
            raise DefinitionError("invalid_input_fields", position)
        schema = skill.inputs.model_json_schema(mode="validation")
        literals = {}
        try:
            for name, binding in step.inputs.items():
                expected = _contract_shape(schema["properties"][name], schema)
                kind = dict(skill.input_kinds).get(name)
                if kind and not isinstance(binding, ReferenceBinding):
                    raise ValueError("Semantic input requires an output")
                adapter = TypeAdapter[object](fields[name].rebuild_annotation())
                limits = (
                    selectors.setdefault(skill.selector.purpose, [])
                    if skill.selector and name == skill.selector.limit_input
                    else None
                )
                if isinstance(binding, ParameterBinding):
                    parameter = definition.parameters[binding.parameter]
                    rule = {r.name: r for r in skill.parameters}[name]
                    parameter.check_destination(
                        rule, expected, fields[name].is_required()
                    )
                    values = list(parameter.enum or [])
                    if parameter.default is not None:
                        values.append(parameter.default)
                    for value in values:
                        adapter.validate_python(value, strict=True)
                        if rule.purpose == "choice" and value not in rule.choices:
                            raise ValueError("Unreviewed choice")
                    if limits is not None:
                        limits.append(parameter.model_dump(exclude_none=True))
                    used.add(binding.parameter)
                    continue
                if isinstance(binding, LiteralBinding):
                    if limits is not None:
                        limits.append({"enum": [binding.literal]})
                    validated = adapter.validate_python(binding.literal, strict=True)
                    preserve_json_types(
                        binding.literal,
                        adapter.dump_python(validated, mode="json", by_alias=True),
                    )
                    literals[name] = binding.literal
                    continue
                if limits is not None:
                    # Selection budgets must be known before any producing step runs.
                    raise ValueError("Unresolved selector limit")
                reference = binding.source
                source = previous_outputs[reference.step]
                actual = _reference_shape(reference, source)
                if (
                    kind
                    and dict(producers[reference.step].output_kinds).get(
                        ".".join(reference.path)
                    )
                    != kind
                ):
                    raise ValueError("Incompatible semantic kind")
                if actual != expected:
                    raise ValueError("Incompatible reference")
            if len(literals) == len(step.inputs):
                skill.validate_input(literals)
        except (KeyError, ValueError, RecursionError):
            raise DefinitionError("invalid_input_binding", position) from None
        previous_outputs[step.id] = skill.output.model_json_schema(mode="serialization")
        producers[step.id] = skill
    if used != definition.parameters.keys():
        raise DefinitionError("unused_parameter")
    for domains in selectors.values():
        try:
            _check_intersection(domains)
        except ValueError:
            raise DefinitionError("incompatible_limits") from None


def validate_document(
    data: object, registry: SkillRegistry, version: int | None = None
) -> WorkflowDefinition:
    validate_safe_values(data, ())
    definition = WorkflowDefinition.model_validate(data)
    if version is not None and version != definition.format_version:
        raise DefinitionError("invalid_version")
    _validate_steps(definition, registry)
    definition._registry = registry
    return definition


def parse_definition(
    source: bytes,
    registry: SkillRegistry = WORKFLOW_SKILLS,
    *,
    protected: tuple[str, ...] = (),
) -> WorkflowDefinition:
    if len(source) > MAX_SOURCE_BYTES:
        raise DefinitionError("resource_limit")
    try:
        data = _load_yaml(source)
        validate_safe_values(data, protected)
        # A YAML boolean must not compare equal to the integer version.
        if not isinstance(data, dict) or type(data.get("format_version")) is not int:
            raise DefinitionError("invalid_schema", section=" at format_version")
        definition = validate_document(data, registry)
    except DefinitionError:
        raise
    except ValidationError as exc:
        location = exc.errors(
            include_input=False, include_context=False, include_url=False
        )[0]["loc"]
        section = location[0] if location else ""
        if section == "steps" and len(location) > 1 and isinstance(location[1], int):
            raise DefinitionError("invalid_schema", location[1] + 1) from None
        safe_section = (
            f" at {section}"
            if section in {"workflow", "steps", "format_version"}
            else ""
        )
        raise DefinitionError("invalid_schema", section=safe_section) from None
    except (ValueError, OverflowError, RecursionError):
        raise DefinitionError("invalid_yaml_or_schema") from None
    return definition
