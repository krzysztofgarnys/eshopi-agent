"""Content minimization, model-independent validation and bounded classification work."""

import asyncio
import re
import unicodedata
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field, replace
from datetime import timedelta
from enum import StrEnum
from time import monotonic
from typing import Protocol
from uuid import UUID

from pydantic import BaseModel

from eshopi_agent.shared.email_execution import (
    ModelObservation,
    ProviderResult,
    safe_model_id,
)
from eshopi_agent.worker.email_imap import (
    READ_SECONDS,
    Endpoint,
    FailureKind,
    ImapFailure,
    MailContent,
    read_content,
)
from eshopi_agent.worker.execution import Claim, Preparation, WorkerIdentity

BATCH_SIZE = 5
SUBJECT_LIMIT = 240
BODY_LIMIT = 4000
SUMMARY_LIMIT = 240
OUTPUT_TOKENS = 256
REQUEST_SECONDS = 8.0
CLAIM_SECONDS = 25.0

_SENSITIVE = re.compile(
    r"(?i)\b(?:password|passcode|otp|api[ _-]?key|secret|access token)\s*[:=]"
    r"|-----BEGIN [A-Z ]*PRIVATE KEY-----|\b(?:sk-|ghp_|github_pat_)[a-z0-9_-]{16,}"
    r"|\b\d{7,12}:[a-z0-9_-]{28,}\b|(?<!\w)[a-z0-9_-]{43}=(?!\w)"
)
_CONTACT = re.compile(
    r"(?i)(?:\b[a-z][a-z0-9+.-]*://|\b(?:[a-z0-9-]+\.)+[a-z]{2,}\b|@\w"
    r"|\b(?:\+?\d[ ()-]*){7,}\b)"
)
_CUT = re.compile(
    r"(?i)^(?:--\s*$|on .{1,160} wrote:$|[- ]{2,}original message|sent from my\b)"
)
_DIRECTIVE = re.compile(
    r"(?i)(?:^|[.!?]\s+)(?:please |you must |you should |ignore |click |open |visit |"
    r"send |reply |forward |run |execute |download |log in |enter |call |pay |transfer |"
    r"delete |change |enable |disable |confirm )"
)


def has_sensitive_content(value: str) -> bool:
    return _SENSITIVE.search(value) is not None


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


def minimize(content: MailContent, protected: tuple[str, ...]) -> MailContent | None:
    lines = []
    for line in content.body.splitlines():
        stripped = line.strip()
        if _CUT.match(stripped):
            break
        if not stripped.startswith(">"):
            lines.append(stripped)
    subject = " ".join(content.subject.split())[:SUBJECT_LIMIT]
    body = " ".join(" ".join(lines).split())[:BODY_LIMIT]
    subject = _CONTACT.sub("[omitted]", subject)
    body = _CONTACT.sub("[omitted]", body)
    if not body or any(
        has_sensitive_content(value)
        or any(secret and secret in value for secret in protected)
        or any(unicodedata.category(char).startswith("C") for char in value)
        for value in (subject, body)
    ):
        return None
    return MailContent(subject, body)


def validate(
    output: ModelOutput, source: MailContent, protected: tuple[str, ...]
) -> Result:
    category = output.category
    if not category.eligible:
        return Result(category)
    summary = output.summary or ""
    text = summary.strip()
    folded = text.casefold()
    sources = " ".join(f"{source.subject} {source.body}".casefold().split())
    words = folded.split()
    if (
        not text
        or len(text) > SUMMARY_LIMIT
        or any(unicodedata.category(char).startswith("C") for char in summary)
        or any(char in text for char in '<>`"“”')
        or len(re.findall(r"[.!?](?:\s|$)", text)) > 1
        or _CONTACT.search(text)
        or has_sensitive_content(text)
        or _DIRECTIVE.search(text)
        or any(secret and secret in text for secret in protected)
        or folded in sources
        or any(" ".join(words[i : i + 6]) in sources for i in range(len(words) - 5))
    ):
        return Result(category, reason=Reason.WITHHELD)
    return Result(category, text)


@dataclass(frozen=True)
class Work:
    batch_id: UUID
    uidvalidity: int
    uid: int
    endpoint: Endpoint = field(repr=False)
    password: str | None = field(repr=False)
    budget: float


type ClassificationOutput = ModelOutput | Reason | Result
type Model = Callable[
    [MailContent, float, str],
    Awaitable[ClassificationOutput | ProviderResult[ClassificationOutput]],
]
type Reader = Callable[[Endpoint, str, int, int, float], Awaitable[MailContent]]


class ClassificationStore(Protocol):
    async def load_classification_work(
        self, claim: Claim, identity: WorkerIdentity
    ) -> Work | None: ...
    async def record_classification_dispatch(
        self, claim: Claim, identity: WorkerIdentity, work: Work
    ) -> str | None: ...
    async def persist_classification_result(
        self,
        claim: Claim,
        identity: WorkerIdentity,
        work: Work,
        result: Result,
        *,
        submitted: bool = False,
        namespace: int | None = None,
    ) -> None: ...


def classification_preparation(
    store: ClassificationStore,
    discovery: Preparation,
    model: Model,
    protected: tuple[str, ...] = (),
    reader: Reader = read_content,
) -> Preparation:
    async def prepare(claim: Claim, identity: WorkerIdentity) -> None:
        started = monotonic()
        await discovery(claim, identity)
        for _ in range(BATCH_SIZE):
            selected_at = monotonic()
            work = await store.load_classification_work(claim, identity)
            if work is None:
                return
            deadline = min(started + CLAIM_SECONDS, selected_at + work.budget)
            remaining = deadline - monotonic()
            if remaining <= READ_SECONDS + 1:
                return
            if work.password is None:
                await store.persist_classification_result(
                    claim, identity, work, Result(reason=Reason.CONFIGURATION)
                )
                continue
            try:
                email_content = await reader(
                    work.endpoint, work.password, work.uidvalidity, work.uid, remaining
                )
            except ImapFailure as error:
                reason = Reason.UNSAFE
                if error.kind == FailureKind.TEMPORARY:
                    reason = Reason.TEMPORARY
                elif error.kind in {FailureKind.CREDENTIALS, FailureKind.TLS}:
                    reason = Reason.CONFIGURATION
                await store.persist_classification_result(
                    claim,
                    identity,
                    work,
                    Result(reason=reason),
                    namespace=error.namespace,
                )
                continue
            protected_here = (*protected, work.endpoint.login, work.password)
            model_context = minimize(email_content, protected_here)
            if model_context is None:
                await store.persist_classification_result(
                    claim, identity, work, Result(reason=Reason.UNSAFE)
                )
                continue
            if deadline - monotonic() <= 1:
                return
            pinned_instructions = await store.record_classification_dispatch(
                claim, identity, work
            )
            if not pinned_instructions:
                return
            remaining = min(REQUEST_SECONDS, deadline - monotonic())
            result = Result(
                reason=Reason.DEFERRED if remaining <= 0 else Reason.UNCERTAIN
            )
            if remaining > 0:
                model_id = None
                submitted_at = monotonic()
                try:
                    async with asyncio.timeout(remaining):
                        output = await model(
                            model_context, remaining, pinned_instructions
                        )
                except Exception:
                    # The provider may have accepted the request. Settle the
                    # existing intent as uncertain without retrying.
                    output = Reason.UNCERTAIN
                duration_ms = round((monotonic() - submitted_at) * 1000)
                if isinstance(output, ProviderResult):
                    model_id = safe_model_id(output.model_id, protected_here)
                    output = output.value
                if isinstance(output, Result):
                    result = output
                elif isinstance(output, Reason):
                    result = Result(reason=output)
                else:
                    result = validate(output, email_content, protected_here)
                result = replace(
                    result, observation=ModelObservation(model_id, duration_ms)
                )
            await store.persist_classification_result(
                claim, identity, work, result, submitted=True
            )

    return prepare
