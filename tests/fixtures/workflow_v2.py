from dataclasses import replace
from pathlib import Path
from uuid import uuid4

from pydantic import Field
from sqlalchemy.ext.asyncio import AsyncSession

from eshopi_agent.shared.conversation_views import Scope
from eshopi_agent.workflows.skills import (
    Authorization,
    ContractModel,
    Effect,
    ParameterRule,
    Resource,
    RetryPolicy,
    Selector,
    Skill,
    SkillRegistry,
    Turn,
)

SOURCE = Path(__file__).with_suffix(".yaml").read_bytes()


class Select(ContractModel):
    alias: str = Field(min_length=1, max_length=32)
    limit: int = Field(ge=1, le=5)
    enabled: bool = False


class Batch(ContractModel):
    batch: str


SELECT = Skill(
    "fixture.select",
    1,
    "Select stock",
    Select,
    Batch,
    Effect.ITEM_MANAGED,
    Authorization("read_stock", "resource"),
    RetryPolicy(2, 120),
    parameters=(
        ParameterRule("alias", "resource"),
        ParameterRule("limit", "scalar"),
        ParameterRule("enabled", "scalar"),
    ),
    output_kinds=(("batch", "stock"),),
    target_input="alias",
    selector=Selector("stock", "limit"),
    turn=Turn(30, 25),
)
CONSUME = Skill(
    "fixture.consume",
    1,
    "Consume",
    Batch,
    Batch,
    Effect.PURE,
    None,
    RetryPolicy(1, 5),
    input_kinds=(("batch", "stock"),),
)


class Catalog:
    def __init__(self, scope: Scope, lease: int = 30):
        self.scope = scope
        self.entries = {
            alias: Resource(id=uuid4(), generation=1, grant=uuid4())
            for alias in ("shop", "support")
        }
        self.registry = SkillRegistry(
            (replace(SELECT, turn=Turn(lease, lease - 5)), CONSUME),
            resolve_resource=self.resolve,
        )

    async def resolve(
        self, session: AsyncSession, scope: Scope, action: str, alias: str, lock: bool
    ) -> Resource | None:
        return (
            self.entries.get(alias)
            if scope == self.scope and action == "read_stock"
            else None
        )


def repeated(second: bytes = b"literal: 3", reverse: bool = False) -> bytes:
    top, steps = SOURCE.split(b"steps:")
    first = steps.split(b"  - id: consume")[0]
    other = first.replace(b"id: select", b"id: again").replace(
        b"parameter: limit", second
    )
    if second == b"parameter: other":
        top += b"  other: {type: integer, required: false, default: 3, minimum: 1, maximum: 5}\n"
    return top + b"steps:" + (other + first if reverse else first + other)
