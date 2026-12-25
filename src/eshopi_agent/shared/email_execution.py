"""Safe observations from a bounded email model call."""

import re
from dataclasses import dataclass, field

_MODEL_ID = re.compile(r"[A-Za-z0-9._:/-]{1,128}")
_SECRET = re.compile(
    r"(?i)(?:\b(?:sk-|gh[pousr]_|github_pat_|xox[baprs]-|glpat-|AIza)[a-z0-9_-]{16,}"
    r"|\b(?:akia|asia)[a-z0-9]{16}\b|\b\d{7,12}:[a-z0-9_-]{28,}\b|://)"
)


def safe_model_id(value: object, protected: tuple[str, ...] = ()) -> str | None:
    if (
        isinstance(value, str)
        and _MODEL_ID.fullmatch(value)
        and not _SECRET.search(value)
        and not any(secret and secret in value for secret in protected)
    ):
        return value
    return None


@dataclass(frozen=True)
class ProviderResult[T]:
    value: T = field(repr=False)
    model_id: str | None = None


@dataclass(frozen=True)
class ModelObservation:
    model_id: str | None
    duration_ms: int


class EvaluationUnavailable(Exception):
    """The provider did not return a generation result that can be scored."""
