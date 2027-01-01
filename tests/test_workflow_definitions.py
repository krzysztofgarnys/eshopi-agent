from dataclasses import replace
from pathlib import Path

import pytest

from eshopi_agent.workflows.definitions import DefinitionError, parse_definition
from eshopi_agent.workflows.skills import (
    WORKFLOW_SKILLS,
    ContractModel,
    Effect,
    FormatCountsInputs,
    InventoryOutput,
    RetryPolicy,
    Skill,
    SkillRegistry,
)


def workflow_yaml(
    steps: str = "  - {id: notify, skill: telegram.notify, contract_version: 1, inputs: {text: {literal: on}}}\n",
) -> bytes:
    return (
        "format_version: 1\nworkflow: {id: daily-report, name: Report}\nsteps:\n"
        + steps
    ).encode()


@pytest.mark.parametrize("count", (0, 1, 32, 33))
def test_step_count_boundaries(count: int) -> None:
    data = (
        workflow_yaml(
            "".join(
                f"  - {{id: notify-{i}, skill: telegram.notify, contract_version: 1, "
                "inputs: {text: {literal: on}}}\n"
                for i in range(count)
            )
        )
        if count
        else workflow_yaml().split(b"steps:")[0] + b"steps: []"
    )
    if 1 <= count <= 32:
        assert len(parse_definition(data).steps) == count
    else:
        with pytest.raises(DefinitionError):
            parse_definition(data)


@pytest.mark.parametrize(
    "bad",
    [
        b"---\n" + b"x: " + b"a" * 65536,
        b"x: " + b"[" * 18 + b"1" + b"]" * 18,
        b"x: [" + b"0," * 4097 + b"]",
        b"x: &anchor [a]\ny: *anchor",
        b"x: !!str anything",
        b"x: {<<: {other: field}}",
        b"x: 1\nx: 2",
        b"{true: string}",
        b"---\nx: 1\n---\nx: 2",
        b"%YAML 1.1\n---\nx: 1",
        b"\xff",
    ],
)
def test_restricted_yaml_rejects_unsafe_structure(bad: bytes) -> None:
    with pytest.raises(DefinitionError, match="Workflow import rejected"):
        parse_definition(bad)


@pytest.mark.parametrize(
    ("old", "new"),
    [
        (b"version: 1", b"version: 2"),
        (b"contract_version: 1", b"contract_version: 8"),
        (b"literal: on", b"literal: 1e500"),
        (b"literal: on", b"literal: true"),
        (b"literal: on", b"literal: null"),
        (b"literal: on", b"literal: on, from: {}"),
        (b"literal: on", b"literal: on\0"),
        (b"literal: on", b'literal: "\\0"'),
        (b"literal: on", b"from: {step: notify, path: [delivered]}"),
        (b"literal: on", b"from: {step: later, path: [text]}"),
        (b"literal: on", b"literal: on, script: 'raise SystemExit'"),
        (b"name: Report", b"name: Report, source: https://example.test"),
    ],
)
def test_invalid_contracts_fail_without_echoing_values(old: bytes, new: bytes) -> None:
    with pytest.raises(DefinitionError, match="Workflow import rejected") as problem:
        parse_definition(workflow_yaml().replace(old, new))
    assert "example.test" not in str(problem.value)
    assert "raise SystemExit" not in str(problem.value)


def test_literal_on_is_preserved_and_protected_values_are_rejected() -> None:
    data = workflow_yaml()
    assert parse_definition(data).steps[0].inputs["text"].model_dump() == {
        "literal": "on"
    }
    with pytest.raises(DefinitionError, match="protected_value") as problem:
        parse_definition(
            data.replace(b"on}}", b"hidden-demo-value}}"),
            protected=("hidden-demo-value",),
        )
    assert "hidden-demo-value" not in str(problem.value)


def test_reference_workflow_imports_and_protects_typed_bindings() -> None:
    contract = Path(
        "specs/017-workflow-engine-foundation/contracts/workflow-definition.md"
    )
    email_yaml = (
        contract.read_text(encoding="utf-8")
        .split("```yaml\n")[1]
        .split("```")[0]
        .encode()
    )
    assert [step.id for step in parse_definition(email_yaml).steps] == [
        "inventory",
        "summary",
        "notify",
    ]
    stock_yaml = (
        contract.read_text(encoding="utf-8")
        .split("```yaml\n")[2]
        .split("```")[0]
        .encode()
    )

    class StockInputs(ContractModel):
        counts: dict[str, int]

    stock = Skill(
        "fixture.stock_counts",
        1,
        "Stock fixture",
        StockInputs,
        InventoryOutput,
        Effect.PURE,
        None,
        RetryPolicy(1, 5),
    )
    registry = SkillRegistry((*WORKFLOW_SKILLS.descriptors, stock))
    assert [step.id for step in parse_definition(stock_yaml, registry).steps] == [
        "counts",
        "summary",
        "notify",
    ]

    class OptionalInventory(ContractModel):
        sections: dict[str, dict[str, int]] | None = None

    optional_registry = SkillRegistry(
        replace(skill, output=OptionalInventory) if skill is stock else skill
        for skill in registry.descriptors
    )
    with pytest.raises(DefinitionError, match="invalid_input_binding"):
        parse_definition(stock_yaml, optional_registry)

    class FloatTitle(FormatCountsInputs):
        title: float  # type: ignore[assignment]

    float_registry = SkillRegistry(
        replace(skill, inputs=FloatTitle)
        if skill.identifier == "reports.format_counts"
        else skill
        for skill in registry.descriptors
    )
    with pytest.raises(DefinitionError, match="invalid_input_binding"):
        parse_definition(
            stock_yaml.replace(b"literal: Stock Count Fixture", b"literal: 1"),
            float_registry,
        )

    for altered in (
        email_yaml.replace(b"path: [text]", b"path: [missing]"),
        email_yaml.replace(b"path: [text]", b"path: [0]"),
        email_yaml.replace(
            b"step: summary, path: [text]", b"step: inventory, path: [sections]"
        ),
        email_yaml.replace(b"id: summary", b"id: inventory"),
    ):
        with pytest.raises(DefinitionError):
            parse_definition(altered)


def test_v1_vector_and_v2_parameter_contracts() -> None:
    from tests.fixtures.workflow_v2 import CONSUME, SELECT, SOURCE, repeated

    assert (
        parse_definition(workflow_yaml()).canonical_bytes()
        == b'{"format_version":1,"steps":[{"contract_version":1,"id":"notify","inputs":{"text":{"literal":"on"}},"skill":"telegram.notify"}],"workflow":{"id":"daily-report","name":"Report"}}'
    )
    registry = SkillRegistry((SELECT, CONSUME))
    assert parse_definition(SOURCE, registry).normalized()["format_version"] == 2
    assert parse_definition(repeated(), registry)
    for old, new in [
        (b"version: 2", v)
        for v in (
            b"version: true",
            b"version: 2.0",
            b"version: '2'",
            b"version: 3",
            b"version: 1",
        )
    ] + [
        (b"required: true", b"required: false"),
        (b"required: true", b"required: 1"),
        (b"min_length: 1", b"min_length: -1"),
        (b"max_length: 32", b"max_length: 33"),
        (b"mailbox:", b"Mailbox:"),
        (b"limit:", b"mailbox:"),
        (b"default: 2", b"default: null"),
        (b"default: 2", b"default: true"),
        (b"default: 2", b"default: 6"),
        (b"required: false", b"required: true"),
        (b"minimum: 1", b"minimum: 0"),
        (b"minimum: 1", b"minimum: 6"),
        (b"default: 2", b"default: 2, enum: []"),
        (b"default: 2", b"default: 2, enum: [1, 1]"),
        (b"default: 2", b"default: 2, enum: [true, 2]"),
        (b"default: 2", b"default: 2, enum: [1]"),
        (b"parameter: limit", b"parameter: unknown"),
        (b"parameter: limit", b"parameter: limit, literal: 1"),
        (b"parameter: enabled", b"literal: false"),
        (b"step: select", b"step: consume"),
        (b"from: {step: select, path: [batch]}", b"literal: forged"),
        (b"type: boolean", b"type: boolean, minimum: 1"),
        (b"parameters:", b"parameters: &alias"),
        (b"type: integer", b"type: integer, other: 1"),
        (b"parameter: mailbox", b"parameter: enabled"),
    ]:
        with pytest.raises(DefinitionError):
            parse_definition(SOURCE.replace(old, new), registry)
    for invalid in (
        repeated()
        .replace(b"parameter: limit", b"literal: 2")
        .replace(
            b"  limit: {type: integer, required: false, default: 2, minimum: 1, maximum: 5}",
            b"",
        ),
        repeated().replace(b"default: 2, minimum: 1", b"default: 4, minimum: 4"),
        repeated(b"parameter: other")
        .replace(b"default: 2", b"default: 2, enum: [2,4]")
        .replace(b"default: 3", b"default: 3, enum: [1,3]"),
    ):
        with pytest.raises(DefinitionError):
            parse_definition(invalid, registry)


def test_selector_limit_must_be_resolved_before_confirmation() -> None:
    from pydantic import Field

    from tests.fixtures.workflow_v2 import SELECT

    class Empty(ContractModel):
        pass

    class Bounds(ContractModel):
        limit: int = Field(ge=1, le=5)
        enabled: bool

    producer = Skill(
        "fixture.bounds",
        1,
        "Bounds",
        Empty,
        Bounds,
        Effect.PURE,
        None,
        RetryPolicy(1, 5),
    )
    source = Path("tests/fixtures/workflow_future_limit.yaml").read_bytes()
    registry = SkillRegistry((producer, SELECT))
    assert parse_definition(
        source, SkillRegistry((producer, replace(SELECT, selector=None)))
    )
    assert parse_definition(
        source.replace(b"from: {step: source, path: [limit]}", b"literal: 3"), registry
    )
    with pytest.raises(DefinitionError, match="invalid_input_binding"):
        parse_definition(source, registry)
