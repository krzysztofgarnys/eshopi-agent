"""Literal Telegram reply commands. These requests never enter tool inference."""

import json
import re
from uuid import UUID

from sqlalchemy.exc import SQLAlchemyError

from eshopi_agent.bot.email_reply_repository import NO_MATCH, PostgresReplyRequests
from eshopi_agent.bot.outbound_email_repository import (
    PostgresOutboundQueue,
    approved_reply,
)
from eshopi_agent.bot.task_confirmation import (
    CONTEXT_DISCARD,
    SEND_REPLY,
    Confirmation,
    Origin,
)
from eshopi_agent.bot.tools import Approval, Intent, Prepared
from eshopi_agent.shared.outbound_email import ApprovedEmail, safe_content
from eshopi_agent.shared.tasks import StoreUnavailable

POLICY = "email_reply_policy"
DISCARD = "discard_email_reply"
OPERATIONS = frozenset((POLICY, DISCARD, CONTEXT_DISCARD, SEND_REPLY))
COMMANDS = (
    "List recent email in",
    "Show recent email",
    "Draft a reply to",
    "Show reply request",
    "Show reply draft",
    "Edit reply draft",
    "Regenerate reply draft",
    "Discard reply draft",
    "Send reply draft",
    "Enable AI reply drafting for",
    "Disable AI reply drafting for",
)
COMMAND = re.compile(r"^\s*(" + "|".join(COMMANDS) + r")\b", re.IGNORECASE)


class ReplyCommands:
    def __init__(
        self, requests: PostgresReplyRequests, outbound: PostgresOutboundQueue
    ) -> None:
        self._requests = requests
        self._outbound = outbound

    async def propose(
        self, origin: Origin, raw: str, confirmation: Confirmation
    ) -> str:
        match = COMMAND.match(raw)
        if match is None:
            return NO_MATCH
        command = match[1].lower()
        argument, _, extra = raw[match.end() :].lstrip(" \t").partition("\n")
        argument = argument.strip()
        scope = origin.scope
        try:
            if command in {
                "list recent email in",
                "enable ai reply drafting for",
                "disable ai reply drafting for",
            }:
                if extra or re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,31}", argument) is None:
                    return NO_MATCH
                if command == "list recent email in":
                    return await self._requests.enqueue(origin, "discover", argument)
                enable = command.startswith("enable")
                policy = await self._requests.policy_target(scope, argument, enable)
                if policy is None:
                    return NO_MATCH
                target, generation = policy
                action = "Enable" if enable else "Revoke"
                prepared = Prepared(
                    Intent(
                        POLICY,
                        json.dumps(
                            {
                                "target": str(target),
                                "generation": generation,
                                "alias": argument,
                                "enable": enable,
                            }
                        ),
                    ),
                    argument,
                    f"{action} AI reply drafting for this mailbox. Explicit requests can send the "
                    "bounded original subject and plain text and your reply instructions or facts "
                    "to the AI provider. Sending email requires separate confirmation.",
                )
                return confirmation.issue(origin, prepared) or NO_MATCH
            target = UUID(argument)
            if command in {"draft a reply to", "regenerate reply draft"}:
                language = None
                facts: list[str] = []
                instructions = ""
                reading_facts = False
                for line in extra.splitlines():
                    if not line.strip():
                        continue
                    if (
                        line in {"Language: en", "Language: pl"}
                        and language is None
                        and not reading_facts
                    ):
                        language = line[-2:]
                    elif (
                        line.startswith("Instructions: ")
                        and not instructions
                        and not reading_facts
                    ):
                        instructions = " ".join(line[14:].split())
                    elif line == "Facts:" and not reading_facts:
                        reading_facts = True
                    elif reading_facts and line.startswith("- "):
                        facts.append(" ".join(line[2:].split()))
                    else:
                        return "Use Language: en or Language: pl, Instructions: text, or a Facts: list."
                if (
                    len(instructions) > 400
                    or len(facts) > 5
                    or any(not 1 <= len(fact) <= 160 for fact in facts)
                ):
                    return "Reply instructions or facts are too long."
                if not all(safe_content(value) for value in [instructions, *facts]):
                    return NO_MATCH
                kind = "draft" if command == "draft a reply to" else "regenerate"
                return await self._requests.enqueue(
                    origin, kind, target, language, tuple(facts), instructions
                )
            if command in {"show recent email", "show reply request"} and not extra:
                return await self._requests.show_request(
                    scope, target, command == "show recent email"
                )
            return await self._draft_command(
                origin, confirmation, command, target, extra
            )
        except (ValueError, TypeError):
            return NO_MATCH
        except (SQLAlchemyError, StoreUnavailable):
            return "The reply request could not be verified. Check its saved status before retrying."

    async def _draft_command(
        self,
        origin: Origin,
        confirmation: Confirmation,
        command: str,
        draft_id: UUID,
        extra: str,
    ) -> str:
        scope = origin.scope
        if command == "discard reply draft" and not extra:
            revision = await self._requests.discard_revision(scope, draft_id)
            if revision is None:
                return NO_MATCH
            prepared = Prepared(
                Intent(
                    DISCARD, json.dumps({"draft": str(draft_id), "revision": revision})
                )
            )
            return confirmation.issue(origin, prepared) or NO_MATCH
        view = await self._requests.draft(scope, draft_id)
        if view is None:
            return NO_MATCH
        draft, payload, job = view
        if command == "show reply draft" and not extra:
            if job:
                return f"Queued email {job}"
            if payload is None:
                return NO_MATCH
            rendered = (
                f"Reply draft {draft.id} | revision {draft.revision}\n"
                f"Updated: {draft.updated_at.isoformat()}\n"
                f"To: {payload.recipient or '(unavailable)'}\n"
                f"Subject: {payload.subject or '(unavailable)'}\n\n{payload.body}"
            )
            sender = await self._outbound.reply_sender(draft.account_id)
            if sender is not None:
                rendered = f"From: {sender.from_address}\n{rendered}"
            if draft.safe_reason or sender is None:
                rendered = f"Sending is unavailable for this draft.\n{rendered}"
            return (
                rendered
                if len(rendered.encode("utf-16-le")) // 2 <= 4096
                else "Shorten this draft to review it in Telegram."
            )
        if command == "edit reply draft" and extra.startswith("Body:\n"):
            body = extra.removeprefix("Body:\n")
            if (
                not body.strip()
                or len(body) > 4096
                or not safe_content(body, multiline=True)
            ):
                return "Supply a bounded plain-text reply."
            return await self._requests.change(
                scope, origin.delivery_key, draft.id, draft.revision, body
            )
        if extra or payload is None:
            return NO_MATCH
        if command != "send reply draft":
            return NO_MATCH
        sender = await self._outbound.reply_sender(draft.account_id)
        email = approved_reply(draft, payload, sender) if sender else None
        if email is None:
            return "Sending is unavailable for this draft."
        prepared = Prepared(Intent(SEND_REPLY, email.model_dump_json()))
        return (
            confirmation.issue(origin, prepared)
            or "Shorten this draft to review and confirm the complete reply."
        )

    async def confirm(self, approval: Approval) -> str:
        scope, key = approval.scope, approval.delivery_key
        operation, raw = approval.intent.operation, approval.intent.arguments
        try:
            if operation == SEND_REPLY:
                message = ApprovedEmail.model_validate_json(raw)
                if message.reply_draft_id is None:
                    return NO_MATCH
                result = await self._outbound.enqueue(scope, key, message)
                if result.id:
                    if message.reply_locale == "pl":
                        return "Wiadomość została dodana do kolejki. Wynik pojawi się tutaj."
                    if message.reply_locale == "en":
                        return "Email queued. The delivery result will appear here."
                    return f"Queued email {result.id}"
                if result.outcome == "unverified":
                    return "Email queueing could not be verified. Reopen the draft to check for a saved job."
                return NO_MATCH
            data = json.loads(raw)
            if operation in {DISCARD, CONTEXT_DISCARD}:
                changed = await self._requests.change(
                    scope,
                    key,
                    UUID(data["draft"]),
                    data["revision"],
                    None,
                    require_authorization=operation == CONTEXT_DISCARD,
                )
                if operation == CONTEXT_DISCARD and data.get("locale") == "pl":
                    return (
                        "Odrzucono wersję roboczą."
                        if changed != NO_MATCH
                        else "Ta wersja robocza jest niedostępna."
                    )
                return changed
            if operation == POLICY:
                return await self._requests.policy(
                    scope,
                    key,
                    UUID(data["target"]),
                    data["generation"],
                    data["alias"],
                    data["enable"],
                )
        except (ValueError, TypeError, KeyError, SQLAlchemyError, StoreUnavailable):
            pass
        return NO_MATCH
