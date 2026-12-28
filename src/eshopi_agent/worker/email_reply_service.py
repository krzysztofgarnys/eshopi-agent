"""Run at most one explicit mailbox operation per Worker iteration."""

import asyncio
import logging
from time import monotonic

from sqlalchemy.exc import SQLAlchemyError

from eshopi_agent.integrations.imap import (
    ImapFailure,
    read_reply_source,
    recent_messages,
)
from eshopi_agent.integrations.openai_reply import OpenAIEmailReply
from eshopi_agent.persistence.email.reply_execution import PostgresReplyWorker
from eshopi_agent.shared.email_execution import ModelObservation, safe_model_id
from eshopi_agent.shared.email_message import MailContent
from eshopi_agent.shared.outbound_email import safe_content
from eshopi_agent.shared.reply_facts import TRACKING_REFERENCE
from eshopi_agent.shared.reply_rendering import Language
from eshopi_agent.shared.tasks import StoreUnavailable
from eshopi_agent.worker.credential_crypto import CredentialCipher, CredentialError
from eshopi_agent.worker.email_classification import minimize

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
            claim = await self._store.claim_next_operation(self._actor, self._bot)
            if claim is None:
                return False
            LOG.info(
                "request=%s actor=%s operation=%s result=claimed",
                claim.id,
                self._actor,
                claim.kind,
            )
            try:
                mailbox_access = await self._store.authorize_source_read(
                    claim, self._cipher
                )
                if mailbox_access is None or stop.is_set():
                    return True
                protected = (
                    *self._protected,
                    mailbox_access.password,
                    mailbox_access.endpoint.login,
                )
                if claim.kind == "discover":
                    mailbox_namespace, recent = await recent_messages(
                        mailbox_access.endpoint, mailbox_access.password, 15.0
                    )
                    safe_messages = []
                    for message in recent:
                        safe_subject = minimize(
                            MailContent("", message.subject), protected
                        )
                        safe_messages.append(
                            type(message)(
                                message.uid,
                                message.received_at,
                                safe_subject.body[:160]
                                if safe_subject is not None
                                else "",
                            )
                        )
                    await self._store.publish_recent_references(
                        claim, mailbox_namespace, safe_messages
                    )
                    return True
                if mailbox_access.uidvalidity is None or mailbox_access.uid is None:
                    await self._store.record_failure(claim, "source_unavailable")
                    return True
                email_content, envelope = await read_reply_source(
                    mailbox_access.endpoint,
                    mailbox_access.password,
                    mailbox_access.uidvalidity,
                    mailbox_access.uid,
                    15.0,
                )
                contains_secret = any(
                    secret
                    and (
                        secret in email_content.subject or secret in email_content.body
                    )
                    for secret in protected
                )
                model_context = (
                    None if contains_secret else minimize(email_content, protected)
                )
                if stop.is_set():
                    return True
                if model_context is None:
                    await self._store.record_failure(claim, "source_unavailable")
                    return True
                model_dispatch = await self._store.record_model_dispatch(claim)
                if model_dispatch is None:
                    return True
                language: Language | None = None
                if model_dispatch.language == "en":
                    language = "en"
                elif model_dispatch.language == "pl":
                    language = "pl"
                if any(
                    not safe_reply_input(value, protected)
                    for value in [model_dispatch.instructions, *model_dispatch.facts]
                ):
                    await self._store.record_failure(claim, "unsafe_reply_inputs")
                    return True
                submitted_at = monotonic()
                response = await self._provider.draft_observed(
                    model_context,
                    tuple(model_dispatch.facts),
                    model_dispatch.instructions,
                    language,
                    20.0,
                    prompt=model_dispatch.prompt,
                )
                observation = ModelObservation(
                    safe_model_id(response.model_id, protected),
                    round((monotonic() - submitted_at) * 1000),
                )
                generated_draft = response.value
                if generated_draft is None or not safe_content(
                    generated_draft.body, multiline=True
                ):
                    await self._store.record_failure(
                        claim, "draft_unavailable", observation
                    )
                else:
                    await self._store.publish_generated_draft(
                        claim,
                        generated_draft.body,
                        envelope,
                        generated_draft.courtesy_spans,
                        observation=observation,
                    )
                LOG.info(
                    "request=%s actor=%s operation=%s result=processed",
                    claim.id,
                    self._actor,
                    claim.kind,
                )
            except CredentialError:
                await self._store.record_failure(claim, "email_credentials")
            except ImapFailure as error:
                await self._store.record_failure(claim, error.kind.value)
            return True
        except SQLAlchemyError:
            raise StoreUnavailable from None
