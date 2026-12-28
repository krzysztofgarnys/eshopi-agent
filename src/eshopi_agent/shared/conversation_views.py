"""Typed saved references and display data for conversations."""

from dataclasses import dataclass, field
from datetime import datetime
from uuid import UUID

CALLBACK_PREFIX = "r11:"
CONVERSATIONAL_REPLIES_ENABLED = "ESHOPI_CONVERSATIONAL_REPLIES_ENABLED"


@dataclass(frozen=True)
class Scope:
    actor: int
    chat: int
    bot: int


@dataclass(frozen=True)
class Target:
    kind: str
    id: UUID
    revision: int | None = None

    def fields(self) -> dict[str, object]:
        return {"kind": self.kind, "id": str(self.id), "revision": self.revision}

    @classmethod
    def parse(cls, values: dict[str, object]) -> "Target":
        kind, revision = values.get("kind"), values.get("revision")
        if not isinstance(kind, str) or (
            revision is not None and type(revision) is not int
        ):
            raise ValueError("Invalid conversation reference")
        return cls(kind, UUID(str(values["id"])), revision)


@dataclass(frozen=True)
class Button:
    label: str
    token: str


@dataclass(frozen=True)
class Presentation:
    text: str = field(repr=False)
    view_id: UUID | None = None
    buttons: tuple[Button, ...] = ()


@dataclass(frozen=True)
class View:
    text: str = field(repr=False)
    targets: tuple[Target, ...] = ()
    actions: tuple[tuple[str, str, Target], ...] = ()
    deadline: datetime | None = None
