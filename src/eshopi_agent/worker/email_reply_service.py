"""Run at most one explicit mailbox operation per Worker iteration."""

import asyncio
import logging
from time import monotonic

from sqlalchemy.exc import SQLAlchemyError

from eshopi_agent.shared.email_execution import ModelObservation, safe_model_id
from eshopi_agent.shared.outbound_email import safe_content
from eshopi_agent.shared.reply_facts import TRACKING_REFERENCE
from eshopi_agent.shared.tasks import StoreUnavailable
from eshopi_agent.worker.credential_crypto import CredentialCipher, CredentialError
from eshopi_agent.worker.email_classification import minimize
from eshopi_agent.worker.email_imap import (
    ImapFailure,
    MailContent,
    read_reply_source,
    recent_messages,
)
from eshopi_agent.worker.email_reply_repository import PostgresReplyWorker
from eshopi_agent.worker.openai_email_reply import Language, OpenAIEmailReply

LOG = logging.getLogger(__name__)


def safe_reply_input(value: str, protected: tuple[str, ...]) -> bool:
    if not value:
        return True
    if any(secret and secret in value for secret in protected):
        return False
    # Keep the contact filter for all other numbers. This placeholder is only
    # used during validation. The provider receives the exact supplied value.
    checked = TRACKING_REFERENCE.sub(r"\g<label>[tracking number]", value)
    cleaned = minimize(MailContent("", checked), protected)
    return cleaned is not None and cleaned.body == checked


class EmailReplyService:
    def __init__(
        self,
        store: PostgresReplyWorker,
        provider: OpenAIEmailReply,
        cipher: CredentialCipher,
        actor: int,
        bot: int,
        protected: tuple[str, ...],
    ) -> None:
        self._store = store
        self._provider = provider
        self._cipher = cipher
        self._actor = actor
        self._bot = bot
        self._protected = protected

    async def run_one(self, stop: asyncio.Event) -> bool:
        try:
            claim = await self._store.claim(self._actor, self._bot)
            if claim is None:
                return False
            LOG.info(
                "request=%s actor=%s operation=%s result=claimed",
                claim.id,
                self._actor,
                claim.kind,
            )
            try:
                inputs = await self._store.prepare(claim, self._cipher)
                if inputs is None or stop.is_set():
                    return True
                protected = (
                    *self._protected,
                    inputs.password,
                    inputs.endpoint.login,
                )
                if claim.kind == "discover":
                    namespace, messages = await recent_messages(
                        inputs.endpoint, inputs.password, 15.0
                    )
                    safe_messages = [
                        type(message)(
                            message.uid,
                            message.received_at,
                            cleaned.body[:160]
                            if (
                                cleaned := minimize(
                                    MailContent("", message.subject), protected
                                )
                            )
                            is not None
                            else "",
                        )
                        for message in messages
                    ]
                    await self._store.publish_recent(claim, namespace, safe_messages)
                    return True
                if inputs.uidvalidity is None or inputs.uid is None:
                    await self._store.fail(claim, "source_unavailable")
                    return True
                content, envelope = await read_reply_source(
                    inputs.endpoint,
                    inputs.password,
                    inputs.uidvalidity,
                    inputs.uid,
                    15.0,
                )
                contains_secret = any(
                    secret and (secret in content.subject or secret in content.body)
                    for secret in protected
                )
                cleaned = None if contains_secret else minimize(content, protected)
                if stop.is_set():
                    return True
                if cleaned is None:
                    await self._store.fail(claim, "source_unavailable")
                    return True
                dispatch = await self._store.dispatch(claim)
                if dispatch is None:
                    return True
                operation = dispatch.inputs
                language: Language | None = None
                if operation.language == "en":
                    language = "en"
                elif operation.language == "pl":
                    language = "pl"
                if any(
                    not safe_reply_input(value, protected)
                    for value in [operation.instructions, *operation.facts]
                ):
                    await self._store.fail(claim, "unsafe_reply_inputs")
                    return True
                submitted_at = monotonic()
                response = await self._provider.draft_observed(
                    cleaned,
                    tuple(operation.facts),
                    operation.instructions,
                    language,
                    20.0,
                    prompt=dispatch.prompt,
                )
                observation = ModelObservation(
                    safe_model_id(response.model_id, protected),
                    round((monotonic() - submitted_at) * 1000),
                )
                result = response.value
                if result is None or not safe_content(result.body, multiline=True):
                    await self._store.fail(claim, "draft_unavailable", observation)
                else:
                    await self._store.publish_draft(
                        claim,
                        result.body,
                        envelope,
                        result.courtesy_spans,
                        observation=observation,
                    )
                LOG.info(
                    "request=%s actor=%s operation=%s result=processed",
                    claim.id,
                    self._actor,
                    claim.kind,
                )
            except CredentialError:
                await self._store.fail(claim, "email_credentials")
            except ImapFailure as error:
                await self._store.fail(claim, error.kind.value)
            return True
        except SQLAlchemyError:
            raise StoreUnavailable from None
