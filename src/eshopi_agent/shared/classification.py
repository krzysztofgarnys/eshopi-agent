"""Provider-independent classification categories, outcomes, and output schema."""

from dataclasses import dataclass, field
from datetime import timedelta
from enum import StrEnum

from pydantic import BaseModel

from eshopi_agent.shared.email_execution import ModelObservation


class Category(StrEnum):
    IMPORTANT = "important"
    RESPONSE = "requires_response"
    INFORMATIONAL = "informational"
    SPAM = "spam"
    UNCLASSIFIED = "unclassified"

    @property
    def eligible(self) -> bool:
        return self in (self.IMPORTANT, self.RESPONSE)


class Reason(StrEnum):
    CONFIGURATION = "classification_configuration"
    INVALID = "classification_invalid"
    UNSAFE = "classification_unsafe_input"
    WITHHELD = "classification_summary_withheld"
    EXPIRED = "classification_summary_expired"
    TEMPORARY = "classification_temporary"
    UNCERTAIN = "classification_unknown"
    EXHAUSTED = "classification_retry_exhausted"
    CANCELED = "classification_canceled"
    DEFERRED = "classification_deferred"


class ModelOutput(BaseModel, extra="forbid"):
    category: Category
    summary: str | None


@dataclass(frozen=True)
class Result:
    category: Category = Category.UNCLASSIFIED
    summary: str | None = field(default=None, repr=False)
    reason: Reason | None = None
    retry_after: timedelta = timedelta()
    observation: ModelObservation | None = None


type ClassificationOutput = ModelOutput | Reason | Result
