"""English and Polish conversational actions over the existing reply workflow."""

import json
import re
from dataclasses import dataclass, field
from typing import Literal
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from eshopi_agent.bot.conversation_context_repository import (
    CALLBACK_PREFIX,
    ClarificationUnavailable,
    PostgresConversationContext,
    Presentation,
    Target,
    View,
)
from eshopi_agent.bot.email_reply_repository import (
    NO_MATCH,
    FeedbackOutcome,
    PostgresReplyRequests,
    has_scope,
)
from eshopi_agent.bot.outbound_email_repository import (
    PostgresOutboundQueue,
    approved_reply,
)
from eshopi_agent.bot.result_notifications import delivery_view, draft_view, local
from eshopi_agent.bot.task_confirmation import (
    CONTEXT_DISCARD,
    SEND_REPLY,
    Confirmation,
    Origin,
)
from eshopi_agent.bot.tools import Intent, Prepared, Scope
from eshopi_agent.shared.conversational_replies import ConversationViewRow
from eshopi_agent.shared.database import database_now
from eshopi_agent.shared.email_reply import (
    FEEDBACK_COMMENT_LIMIT,
    FEEDBACK_REASONS,
    ReplyDraftRow,
    ReplyOperationRow,
)
from eshopi_agent.shared.outbound_email import safe_content
from eshopi_agent.shared.reply_facts import parcel_facts
from eshopi_agent.shared.rows import EmailAccountRow, OutboundJobRow
from eshopi_agent.shared.tasks import StoreUnavailable

type Language = Literal["en", "pl"]

FEEDBACK_COMMENT_PROMPT = {
    "en": f"Reply to this message with draft feedback (up to {FEEDBACK_COMMENT_LIMIT} characters). Do not include email text or credentials.",
    "pl": f"Odpowiedz na tę wiadomość z opinią o szkicu (do {FEEDBACK_COMMENT_LIMIT} znaków). Nie wklejaj treści e-maila ani danych logowania.",
}

EN_ORDINALS = (
    "first",
    "second",
    "third",
    "fourth",
    "fifth",
    "sixth",
    "seventh",
    "eighth",
    "ninth",
    "tenth",
)
PL_ORDINALS = (
    "pierwszy",
    "drugi",
    "trzeci",
    "czwarty",
    "piąty",
    "szósty",
    "siódmy",
    "ósmy",
    "dziewiąty",
    "dziesiąty",
)
ORDINALS = {
    value: index
    for words in (EN_ORDINALS, PL_ORDINALS)
    for index, value in enumerate(words, 1)
}
ORDINALS.update({str(index): index for index in range(1, 11)})
ORDINALS.update({f"{index}.": index for index in range(1, 11)})
ALIAS = r"[a-z0-9][a-z0-9_-]{0,31}"
COMMANDS: tuple[tuple[str, Language, str], ...] = (
    (
        "discover",
        "en",
        rf"(?:show me|list|show) recent (?:email|emails|messages) (?:in|for) (?P<alias>{ALIAS})",
    ),
    (
        "discover",
        "pl",
        rf"pokaż ostatnie (?:e-maile|maile|wiadomości) z konta (?P<alias>{ALIAS})",
    ),
    (
        "draft",
        "en",
        r"(?:draft a reply|reply) to (?:the )?(?P<ordinal>[\w.]+) (?:email|message)",
    ),
    (
        "draft",
        "pl",
        r"(?:odpisz na|przygotuj odpowiedź na) (?P<ordinal>[\w.]+) (?:e-mail|mail)",
    ),
    ("draft", "en", r"(?:draft a reply|reply) to this (?:email|message)"),
    ("draft", "pl", r"(?:odpisz na|przygotuj odpowiedź na) tę wiadomość"),
    (
        "latest",
        "en",
        rf"show (?:me )?(?:the |my )?latest (?:reply|draft)(?: in (?P<alias>{ALIAS}))?",
    ),
    (
        "latest",
        "pl",
        rf"pokaż ostatnią (?:odpowiedź|wersję roboczą)(?: z konta (?P<alias>{ALIAS}))?",
    ),
    ("review", "en", r"(?:review|show) this (?:reply|draft)"),
    ("review", "pl", r"pokaż tę (?:odpowiedź|wersję roboczą)"),
    (
        "shorten",
        "en",
        r"(?:make (?:it|this reply) shorter|shorten this (?:reply|draft))",
    ),
    ("shorten", "pl", r"skróć (?:ją|tę odpowiedź|tę wersję roboczą)"),
    (
        "regenerate",
        "en",
        r"regenerate (?:this reply|this draft|it)(?: in (?P<language>english|polish))?",
    ),
    (
        "regenerate",
        "pl",
        r"wygeneruj (?:tę odpowiedź|ją) ponownie(?: po (?P<language>angielsku|polsku))?",
    ),
    ("revise", "en", r"revise this (?:reply|draft)"),
    ("revise", "pl", r"zmień tę (?:odpowiedź|wersję roboczą)"),
    ("discard", "en", r"discard this (?:draft|reply)"),
    ("discard", "pl", r"odrzuć tę (?:wersję roboczą|odpowiedź)"),
    ("send", "en", r"send this (?:reply|draft)"),
    ("send", "pl", r"wyślij tę (?:odpowiedź|wersję roboczą)"),
    ("status", "en", r"(?:check|show) (?:the )?delivery status"),
    ("status", "pl", r"(?:sprawdź|pokaż) status wysyłki"),
)
LANGUAGES: dict[str, Language] = {
    "english": "en",
    "polish": "pl",
    "angielsku": "en",
    "polsku": "pl",
    "angielskim": "en",
    "polskim": "pl",
    "angielski": "en",
    "polski": "pl",
    "angielską": "en",
    "polską": "pl",
}
REVISION_LANGUAGE = re.compile(
    r"(?<!\bnot )(?<!\bnie )\b"
    r"(?:in(?:to)? (?:the )?|use |switch (?:the (?:reply|language) )?to )(english|polish)\b"
    r"|(?<!\bnot )(?<!\bdon't )\b"
    r"(?:write|draft|generate|want|need) (?:me )?(?:an? )?(english|polish) (?:reply|response|draft)\b"
    r"|(?<!\bnie )\b(?:po (angielsku|polsku)|w j[ęe]zyku (angielskim|polskim))\b"
    r"|(?<!\bnie )\b(?:przetłumacz|zmień) (?:(?:tę odpowiedź|odpowiedź|ją) )?na (angielski|polski)\b"
    r"|(?<!\bnie )\b(?:napisz|przygotuj|wygeneruj|chcę) (angielską|polską) odpowiedź\b"
)
CALLBACK = re.compile(re.escape(CALLBACK_PREFIX) + r"[0-9a-f]{32}")


@dataclass(frozen=True)
class ReplyIntent:
    action: str
    locale: Language | None = None
    ordinal: int | None = None
    alias: str | None = None
    language: Language | None = None
    data: str = field(default="", repr=False)
    facts: tuple[str, ...] = field(default=(), repr=False)


def revision_instruction(raw: str, locale: Language | None = None) -> ReplyIntent:
    instructions = " ".join(raw.split())
    if not 1 <= len(instructions) <= 400 or not safe_content(raw, multiline=True):
        return ReplyIntent("invalid", locale)
    text = instructions.casefold()
    languages = {
        LANGUAGES[word]
        for match in REVISION_LANGUAGE.finditer(text)
        for word in match.groups()
        if word is not None
    }
    if re.fullmatch(
        r"(?:please )?(?:an? )?(?:english|polish)(?: (?:reply|response|draft))?(?:,? please)?[.!]?",
        text,
    ):
        languages.add("en" if "english" in text else "pl")
    if len(languages) > 1:
        return ReplyIntent("ambiguous_language", locale)
    return ReplyIntent(
        "regenerate",
        locale,
        language=next(iter(languages), None),
        data=instructions,
        facts=parcel_facts(raw),
    )


def interpret(raw: str) -> ReplyIntent | None:
    first, separator, extra = raw.partition("\n")
    first = first.strip()
    if first.casefold() in {"body:", "treść:"} and separator:
        body = extra
        if body.strip() and len(body) <= 4096 and safe_content(body, multiline=True):
            return ReplyIntent(
                "edit", "pl" if first.casefold() == "treść:" else None, data=body
            )
        return ReplyIntent("invalid")
    if raw.strip().casefold().startswith(("instructions: ", "instrukcje: ")):
        label, _, text = raw.strip().partition(":")
        return revision_instruction(
            text, "pl" if label.casefold() == "instrukcje" else None
        )
    if separator:
        return None
    line = " ".join(first.casefold().split()).removesuffix(".").removesuffix("?")
    for action, locale, pattern in COMMANDS:
        match = re.fullmatch(pattern, line)
        if match is None:
            continue
        parts = match.groupdict()
        ordinal = ORDINALS.get(parts.get("ordinal", ""))
        if "ordinal" in parts and ordinal is None:
            continue
        return ReplyIntent(
            action,
            locale,
            ordinal,
            parts.get("alias"),
            LANGUAGES.get(parts.get("language") or ""),
        )
    return None


class ConversationalReplies:
    def __init__(
        self,
        context: PostgresConversationContext,
        requests: PostgresReplyRequests,
        outbound: PostgresOutboundQueue,
        protected: tuple[str, ...],
    ) -> None:
        self.context = context
        self._requests = requests
        self._outbound = outbound
        self._protected = tuple(value for value in protected if value)

    def _safe(self, text: str) -> bool:
        return not any(secret in text for secret in self._protected)

    @staticmethod
    def unavailable(locale: str) -> Presentation:
        return Presentation(
            local(
                locale,
                "That selection is unavailable. Open a current result or ask for a new list.",
                "Ten wybór jest niedostępny. Otwórz aktualny wynik lub poproś o nową listę.",
            )
        )

    async def text(
        self,
        origin: Origin,
        raw: str,
        update_id: int,
        anchor_id: int | None,
        confirmation: Confirmation,
    ) -> Presentation | None:
        intent = interpret(raw)
        revision_followup = intent is None
        safe_input = self._safe(raw)
        if intent is not None and not safe_input:
            return self.unavailable(intent.locale or "en")
        if intent is None:
            intent = revision_instruction(raw)
        try:
            return await self._interact(
                origin,
                intent,
                update_id,
                confirmation,
                anchor_id=anchor_id,
                revision_followup=revision_followup,
                safe_input=safe_input,
            )
        except ClarificationUnavailable:
            return None
        except (SQLAlchemyError, StoreUnavailable, ValueError):
            return self.unavailable(intent.locale or "en")

    async def callback(
        self,
        origin: Origin,
        token: str,
        update_id: int,
        message_id: int,
        confirmation: Confirmation,
    ) -> Presentation:
        if not CALLBACK.fullmatch(token):
            return self.unavailable("en")
        try:
            view = await self.context.anchor(origin.scope, message_id)
            if view is not None:
                for action in view.actions:
                    target = action.get("target")
                    if action["token"] == token and isinstance(target, dict):
                        locale: Language = "pl" if view.locale == "pl" else "en"
                        name = str(action["action"])
                        selected = Target.parse(target)
                        if name.startswith("feedback_") or name in FEEDBACK_REASONS:
                            return await self._feedback_action(
                                origin.scope, view, message_id, selected, name, token
                            )
                        return await self._interact(
                            origin,
                            ReplyIntent(name, locale),
                            update_id,
                            confirmation,
                            selected=selected,
                        )
        except (SQLAlchemyError, StoreUnavailable, ValueError):
            pass
        return self.unavailable("en")

    async def _feedback_action(
        self,
        scope: Scope,
        view: ConversationViewRow,
        message_id: int,
        target: Target,
        action: str,
        token: str,
    ) -> Presentation:
        locale = view.locale
        if action in {"feedback_negative", "feedback_comment"}:
            expected = "draft" if action == "feedback_negative" else "feedback_choices"
            if target.kind != expected or target.revision is None:
                return self.unavailable(locale)
            checked = await self._requests.draft(
                scope, target.id, expected_revision=target.revision
            )
            if checked is None or checked[1] is None:
                return self.unavailable(locale)
            deadline = min(view.expires_at, checked[0].expires_at)
            if action == "feedback_comment":
                prompt = Target("feedback_comment", target.id, target.revision)
                return await self.context.prepare(
                    scope,
                    View(
                        FEEDBACK_COMMENT_PROMPT["pl" if locale == "pl" else "en"],
                        (prompt,),
                        deadline=deadline,
                    ),
                    locale,
                )
            choices = Target("feedback_choices", target.id, target.revision)
            actions = (
                (
                    local(locale, "Factual issue", "Błąd rzeczowy"),
                    FEEDBACK_REASONS[0],
                    choices,
                ),
                (
                    local(locale, "Missing context", "Brak kontekstu"),
                    FEEDBACK_REASONS[1],
                    choices,
                ),
                (
                    local(locale, "Tone or wording", "Ton lub sformułowanie"),
                    FEEDBACK_REASONS[2],
                    choices,
                ),
                (local(locale, "Comment", "Komentarz"), "feedback_comment", choices),
                (
                    local(locale, "Submit without detail", "Zapisz bez szczegółów"),
                    "feedback_skip",
                    choices,
                ),
            )
            return await self.context.prepare(
                scope,
                View(
                    local(locale, "What was unhelpful?", "Co było niepomocne?"),
                    (choices,),
                    actions,
                    deadline,
                ),
                locale,
            )
        outcome = await self._requests.save_feedback(
            scope, view.id, message_id, target, action, token=token
        )
        return self._feedback_ack(outcome, locale)

    async def feedback_reply(
        self, scope: Scope, message_id: int, text: str, locale: str
    ) -> Presentation:
        try:
            view = await self.context.anchor(scope, message_id)
            if view is not None and len(view.references) == 1:
                target = Target.parse(view.references[0])
                if target.kind == "feedback_comment":
                    outcome = await self._requests.save_feedback(
                        scope,
                        view.id,
                        message_id,
                        target,
                        "feedback_comment",
                        comment=text,
                        protected=self._protected,
                    )
                    return self._feedback_ack(outcome, view.locale)
        except (SQLAlchemyError, StoreUnavailable, ValueError):
            pass
        return self.unavailable(locale)

    @classmethod
    def _feedback_ack(cls, outcome: FeedbackOutcome, locale: str) -> Presentation:
        if outcome == "saved":
            return Presentation(
                local(locale, "Feedback saved.", "Opinia została zapisana.")
            )
        if outcome == "recorded":
            return Presentation(
                local(
                    locale, "Feedback already recorded.", "Opinia została już zapisana."
                )
            )
        if outcome == "invalid":
            return Presentation(
                local(
                    locale,
                    "Enter a shorter comment without email text or credentials, or choose Submit without detail.",
                    "Wpisz krótszy komentarz bez treści e-maila i danych logowania albo wybierz Zapisz bez szczegółów.",
                )
            )
        return cls.unavailable(locale)

    async def _interact(
        self,
        origin: Origin,
        intent: ReplyIntent,
        update_id: int,
        confirmation: Confirmation,
        *,
        anchor_id: int | None = None,
        selected: Target | None = None,
        revision_followup: bool = False,
        safe_input: bool = True,
    ) -> Presentation:
        scope, action = origin.scope, intent.action
        accepted = await self.context.accept(
            scope,
            origin.delivery_key,
            update_id,
            intent.locale,
            required_clarification="revise" if revision_followup else None,
        )
        if accepted is None:
            return self.unavailable(intent.locale or "en")
        version, focus, _, locale = accepted
        if not safe_input:
            return self.unavailable(locale)
        if revision_followup and (focus is None or focus.kind != "draft"):
            return self.unavailable(locale)
        if action == "discover" and intent.alias:
            request = await self._requests.request(
                origin, "discover", intent.alias, locale=locale
            )
            return (
                Presentation(
                    local(
                        locale,
                        "I'll post the recent email list here.",
                        "Opublikuję tutaj listę ostatnich e-maili.",
                    )
                )
                if request.operation_id
                else self.unavailable(locale)
            )
        if anchor_id is not None:
            anchor = await self.context.anchor(scope, anchor_id)
            if anchor is None and action != "latest":
                return self.unavailable(locale)
            if anchor is not None:
                selected = self._from_view(anchor.references, intent.ordinal)
                if revision_followup and selected != focus:
                    return self.unavailable(locale)
                if selected is None and action != "latest":
                    return self._choose(locale)
        elif action == "draft" and intent.ordinal is not None and selected is None:
            views = await self.context.lists(scope)
            if len(views) != 1:
                return self._choose(locale)
            selected = self._from_view(views[0].references, intent.ordinal)
            if selected is None:
                return self._choose(locale)
        target = selected or focus
        if action == "latest":
            latest = await self._latest(scope, intent.alias, selected or focus)
            if latest is None:
                return self._choose(locale)
            target, action = latest, "review"
        if target and target.kind == "operation":
            target = await self._result_target(scope, target.id)
            if target is None:
                return Presentation(
                    local(
                        locale,
                        "The reply is still pending or unavailable. Ask to show the latest reply.",
                        "Odpowiedź jest w toku lub niedostępna. Poproś o pokazanie ostatniej odpowiedzi.",
                    )
                )
        if target is None:
            return self._choose(locale)
        if action == "draft" and target.kind == "email":
            request = await self._requests.request(
                origin, "draft", target.id, locale=locale
            )
            if request.operation_id:
                await self.context.set_focus(
                    scope, version, Target("operation", request.operation_id)
                )
                return Presentation(
                    local(
                        locale,
                        "I'll post the draft result here.",
                        "Opublikuję tutaj wynik przygotowania odpowiedzi.",
                    )
                )
            if request.draft_id:
                current = await self._requests.draft(scope, request.draft_id)
                if current is not None and current[1] is not None:
                    target = Target("draft", current[0].id, current[0].revision)
                    action = "review"
            if action == "draft":
                return self.unavailable(locale)
        if target.kind != "draft" or target.revision is None:
            return self._choose(locale)
        if action == "ambiguous_language":
            return Presentation(
                local(
                    locale,
                    "Choose one reply language: English or Polish.",
                    "Wybierz jeden język odpowiedzi: angielski lub polski.",
                )
            )
        if action == "status":
            async with self._requests._session.begin() as session:
                job_id = await session.scalar(
                    select(OutboundJobRow.id)
                    .join(
                        ReplyDraftRow, ReplyDraftRow.id == OutboundJobRow.reply_draft_id
                    )
                    .where(
                        ReplyDraftRow.id == target.id,
                        ReplyDraftRow.revision == target.revision,
                        OutboundJobRow.actor_id == scope.actor,
                        OutboundJobRow.chat_id == scope.chat,
                        OutboundJobRow.bot_id == scope.bot,
                    )
                )
                view = (
                    await delivery_view(session, scope, job_id, locale)
                    if job_id
                    else None
                )
                return (
                    Presentation(view.text)
                    if view is not None
                    else self.unavailable(locale)
                )
        return await self._draft_action(
            origin, action, intent, target, version, locale, confirmation
        )

    @staticmethod
    def _from_view(
        items: list[dict[str, object]], ordinal: int | None
    ) -> Target | None:
        if ordinal is not None:
            return (
                Target.parse(items[ordinal - 1]) if 0 < ordinal <= len(items) else None
            )
        return Target.parse(items[0]) if len(items) == 1 else None

    @staticmethod
    def _choose(locale: str) -> Presentation:
        return Presentation(
            local(
                locale,
                "Reply to the relevant email list or draft to choose which one you mean.",
                "Odpowiedz na właściwą listę e-maili lub wersję roboczą, aby ją wskazać.",
            )
        )

    async def _result_target(self, scope: Scope, operation_id: UUID) -> Target | None:
        async with self._requests._session() as session:
            row = await session.get(ReplyOperationRow, operation_id)
            if row is None or not has_scope(row, scope) or row.draft_id is None:
                return None
            revision = (
                row.result_draft_revision
                if row.state == "completed"
                else (
                    row.draft_revision if row.state in {"failed", "expired"} else None
                )
            )
            return Target("draft", row.draft_id, revision) if revision else None

    async def _latest(
        self, scope: Scope, alias: str | None, focus: Target | None
    ) -> Target | None:
        async with self._requests._session() as session:
            query = select(
                ReplyDraftRow.id, ReplyDraftRow.revision, ReplyDraftRow.account_id
            ).where(
                ReplyDraftRow.actor_id == scope.actor,
                ReplyDraftRow.chat_id == scope.chat,
                ReplyDraftRow.bot_id == scope.bot,
                ReplyDraftRow.state == "open",
                ReplyDraftRow.expires_at > await database_now(session),
            )
            explicit = alias is not None
            if alias is not None:
                query = query.join(
                    EmailAccountRow, EmailAccountRow.id == ReplyDraftRow.account_id
                ).where(EmailAccountRow.alias == alias)
            elif focus is not None and focus.kind in {"draft", "operation"}:
                source = (
                    await session.get(ReplyDraftRow, focus.id)
                    if focus.kind == "draft"
                    else await session.get(ReplyOperationRow, focus.id)
                )
                if source is not None and has_scope(source, scope):
                    query = query.where(ReplyDraftRow.account_id == source.account_id)
                    explicit = True
            rows = (
                await session.execute(
                    query.order_by(
                        ReplyDraftRow.updated_at.desc(), ReplyDraftRow.id
                    ).limit(30)
                )
            ).all()
        found: Target | None = None
        account = None
        for draft_id, revision, account_id in rows:
            if account_id == account:
                continue
            if (
                await self._requests.draft(scope, draft_id, expected_revision=revision)
                is not None
            ):
                if found is not None:
                    return None
                found, account = Target("draft", draft_id, revision), account_id
                if explicit:
                    break
        return found

    async def _draft_action(
        self,
        origin: Origin,
        action: str,
        intent: ReplyIntent,
        target: Target,
        version: int,
        locale: str,
        confirmation: Confirmation,
    ) -> Presentation:
        scope, draft_id, revision = origin.scope, target.id, target.revision
        assert revision is not None
        checked = await self._requests.draft(
            scope, draft_id, expected_revision=revision
        )
        if checked is None:
            return self.unavailable(locale)
        draft, payload, _ = checked
        if payload is None:
            return self.unavailable(locale)
        if action == "regenerate":
            request = await self._requests.request(
                origin,
                "regenerate",
                draft_id,
                intent.language,
                facts=intent.facts,
                instructions=intent.data,
                expected_revision=revision,
                locale=locale,
            )
            if request.operation_id:
                await self.context.set_focus(
                    scope, version, Target("operation", request.operation_id)
                )
                return Presentation(
                    local(
                        locale,
                        "I'll post the revision result here.",
                        "Opublikuję tutaj wynik zmiany.",
                    )
                )
            return self.unavailable(locale)
        if action in {"shorten", "edit"}:
            changed = await self._requests.change(
                scope,
                origin.delivery_key,
                draft_id,
                revision,
                intent.data if action == "edit" else None,
                require_authorization=True,
                shorten=action == "shorten",
            )
            if changed == "shortening_unavailable":
                return Presentation(
                    local(
                        locale,
                        "Send the shorter text in a Body: block.",
                        "Wyślij krótszą odpowiedź w bloku Treść:.",
                    )
                )
            if changed == NO_MATCH:
                return self.unavailable(locale)
            return await self._draft_action(
                origin,
                "review",
                intent,
                Target("draft", draft_id, revision + 1),
                version,
                locale,
                confirmation,
            )
        await self.context.set_focus(
            scope, version, target, "revise" if action == "revise" else None
        )
        if action == "revise":
            prompt = local(
                locale,
                "Tell me what to change in this draft.",
                "Napisz, co zmienić w tej wersji roboczej.",
            )
            return await self.context.prepare(
                scope, View(prompt, (target,), deadline=draft.expires_at), locale
            )
        sender = await self._outbound.reply_sender(draft.account_id)
        if action == "review":
            view = draft_view(
                draft, payload, locale, sender.from_address if sender else None
            )
            return (
                await self.context.prepare(scope, view, locale)
                if self._safe(view.text)
                else self.unavailable(locale)
            )
        if action == "discard":
            prepared = Prepared(
                Intent(
                    CONTEXT_DISCARD,
                    json.dumps(
                        {"draft": str(draft_id), "revision": revision, "locale": locale}
                    ),
                )
            )
        elif action == "send" and sender is not None:
            email = approved_reply(
                draft, payload, sender, locale="pl" if locale == "pl" else "en"
            )
            if email is None:
                return self.unavailable(locale)
            prepared = Prepared(Intent(SEND_REPLY, email.model_dump_json()))
        else:
            return self.unavailable(locale)
        preview = confirmation.issue(origin, prepared)
        return (
            Presentation(preview)
            if preview and self._safe(preview)
            else self.unavailable(locale)
        )
