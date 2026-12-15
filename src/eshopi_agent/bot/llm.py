"""Provider-independent contract for stateless text generation."""

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Literal, Protocol


@dataclass(frozen=True)
class TextMessage:
    role: Literal["user", "assistant"]
    text: str = field(repr=False)


@dataclass(frozen=True)
class GenerationRequest:
    system_prompt: str = field(repr=False)
    messages: tuple[TextMessage, ...] = field(repr=False)
    deadline_seconds: float = 10


class GenerationFailure(StrEnum):
    PROVIDER_ERROR = "provider_error"
    TIMEOUT = "timeout"
    UNUSABLE_OUTPUT = "unusable_output"


class TextGenerator(Protocol):
    async def generate(self, request: GenerationRequest) -> str | GenerationFailure: ...


@dataclass(frozen=True)
class FunctionDefinition:
    name: str
    description: str
    parameters: dict[str, object]


@dataclass(frozen=True)
class FunctionProposal:
    name: str
    arguments: str = field(repr=False)


class FunctionProposer(Protocol):
    async def propose(
        self, request: GenerationRequest, definitions: tuple[FunctionDefinition, ...]
    ) -> FunctionProposal | GenerationFailure | None: ...
