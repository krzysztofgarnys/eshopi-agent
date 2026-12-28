"""Email content and validated reply addressing and thread values."""

import re
from dataclasses import dataclass, field

ID_ATOM = r"[A-Za-z0-9!#$%&'*+/=?^_`{|}~-]+"
MESSAGE_ID = re.compile(
    rf"<{ID_ATOM}(?:\.{ID_ATOM})*@{ID_ATOM}(?:\.{ID_ATOM})*>", re.ASCII
)


@dataclass(frozen=True)
class ReplyThread:
    parent: str
    references: tuple[str, ...]

    def __post_init__(self) -> None:
        if (
            not self.references
            or self.references[-1] != self.parent
            or len(self.references) > 10
            or len(" ".join(self.references)) > 1000
            or len(set(self.references)) != len(self.references)
            or any(
                len(item) > 985 or not MESSAGE_ID.fullmatch(item)
                for item in self.references
            )
        ):
            raise ValueError("Invalid reply thread")


@dataclass(frozen=True)
class ReplyEnvelope:
    recipient: str
    subject: str = field(repr=False)
    thread: ReplyThread


@dataclass(frozen=True)
class MailContent:
    subject: str = field(repr=False)
    body: str = field(repr=False)
