"""Prompt and evaluation data used by the workflows."""

from dataclasses import dataclass, field
from typing import Literal

type Capability = Literal["classification", "reply"]


@dataclass(frozen=True)
class PromptSnapshot:
    id: int
    version: str
    instructions: str = field(repr=False)


@dataclass(frozen=True)
class EvaluationReport:
    capability: str
    dataset_revision_id: str
    check_revision: str
    judge_prompt_revision_id: str | None
    model: str
    judge_model: str | None
    state: str
    results: list[dict[str, object]]
