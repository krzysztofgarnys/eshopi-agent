"""Render authorized email results and deliver them once through the existing Bot."""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from datetime import datetime
from time import monotonic
from uuid import UUID

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession
from telegram import Bot, InlineKeyboardButton, InlineKeyboardMarkup, LinkPreviewOptions
from telegram.error import BadRequest, Forbidden, RetryAfter, TelegramError

from eshopi_agent.bot.tools import Scope
from eshopi_agent.persistence.conversation.context import PostgresConversationContext
from eshopi_agent.persistence.conversation.result_notifications import (
    Notice,
    PostgresResultNotifications,
)
from eshopi_agent.persistence.conversation.result_sources import (
    load_discovered_references,
    load_exact_draft_result,
    load_recovery_notice_result,
    load_reply_operation_result,
)
from eshopi_agent.persistence.email.reply_requests import (
    ReplyDeliveryStatus,
    load_reply_delivery_status,
)
from eshopi_agent.shared.conversation_views import Presentation, Target, View
from eshopi_agent.shared.email_recovery import ONGOING
from eshopi_agent.shared.email_reply import ReplyDraftPayloadRow, ReplyDraftRow
from eshopi_agent.shared.outbound_email import LABELS, EmailState

LOG = logging.getLogger(__name__)


def local(locale: str, english: str, polish: str) -> str:
    return polish if locale == "pl" else english


def draft_view(
    draft: ReplyDraftRow,
    payload: ReplyDraftPayloadRow,
    locale: str,
    sender: str | None,
) -> View:
    title = local(locale, "Email reply", "Odpowiedź e-mail")
    text = (
        f"{title} · {draft.revision}\n"
        + local(locale, "From", "Od")
        + f": {sender or '—'}\n"
        + local(locale, "To", "Do")
        + f": {payload.recipient or '—'}\n"
        + local(locale, "Subject", "Temat")
        + f": {payload.subject or '—'}\n\n{payload.body}"
    )
    visible = len(text.encode("utf-16-le")) // 2 <= 4000
    if not visible:
        text = local(
            locale,
            "Shorten this draft to review it here.",
            "Skróć wersję roboczą, aby ją tutaj sprawdzić.",
        )
    target = Target("draft", draft.id, draft.revision)
    actions: tuple[tuple[str, str, Target], ...] = (
        (local(locale, "Review", "Pokaż"), "review", target),
        (local(locale, "Revise", "Zmień"), "revise", target),
        (local(locale, "Discard", "Odrzuć"), "discard", target),
        (local(locale, "Send", "Wyślij"), "send", target),
    )
    if visible:
        actions += (
            (local(locale, "Helpful", "Pomocna"), "feedback_positive", target),
            (local(locale, "Not helpful", "Niepomocna"), "feedback_negative", target),
        )
    return View(text, (target,), actions, draft.expires_at)


async def _operation_view(
    session: AsyncSession, notice: Notice, now: datetime
) -> View | None:
    locale = notice.locale
    unknown = View(
        local(
            locale,
            "Email request ended. Its result is unavailable.",
            "Zakończono żądanie e-mail. Wynik jest niedostępny.",
        )
    )
    operation_result = await load_reply_operation_result(session, notice)
    if operation_result is None:
        return None
    if operation_result == "unavailable":
        return unknown
    operation, account_alias = operation_result
    if operation.state != "completed":
        if operation.state == "expired":
            description = local(
                locale, "Email request expired.", "Żądanie e-mail wygasło."
            )
        elif operation.safe_reason in {"draft_unavailable", "generation_unavailable"}:
            description = local(
                locale,
                "Drafting failed. Specify English or Polish or edit the existing draft.",
                "Nie udało się przygotować odpowiedzi. Wybierz język angielski lub polski albo edytuj istniejącą wersję.",
            )
        else:
            description = local(
                locale,
                "Email request did not complete. Check the mailbox and request a fresh result.",
                "Żądanie e-mail nie zostało wykonane. Sprawdź konto i poproś o nowy wynik.",
            )
        return View(f"{account_alias}: {description}")
    if operation.kind == "discover":
        references = await load_discovered_references(session, notice, operation, now)
        if not references:
            return View(
                f"{account_alias}: "
                + local(
                    locale,
                    "No current messages to show.",
                    "Brak aktualnych wiadomości do wyświetlenia.",
                )
            )
        targets = tuple(Target("email", ref.id) for ref in references)
        heading = local(locale, "Recent email in", "Ostatnie e-maile na koncie")
        lines = [
            f"{i}. {ref.subject or local(locale, '(no subject)', '(bez tematu)')}"
            for i, ref in enumerate(references, 1)
        ]
        label = local(locale, "Reply to", "Odpowiedz na")
        actions = tuple(
            (f"{label} {i}", "draft", target) for i, target in enumerate(targets, 1)
        )
        return View(
            f"{heading} {account_alias}\n" + "\n".join(lines),
            targets,
            actions,
            min(ref.expires_at for ref in references),
        )
    draft_result = await load_exact_draft_result(session, notice, operation, now)
    if draft_result is None:
        return unknown
    if draft_result == "changed":
        return View(
            f"{account_alias}: "
            + local(
                locale,
                "The draft changed. Ask to show the current reply.",
                "Wersja robocza zmieniła się. Poproś o pokazanie aktualnej odpowiedzi.",
            )
        )
    draft, payload, sender_address = draft_result
    view = draft_view(draft, payload, locale, sender_address)
    return View(
        f"{account_alias} · {view.text}", view.targets, view.actions, view.deadline
    )


async def render_notice(
    session: AsyncSession, notice: Notice, now: datetime
) -> View | None:
    if notice.kind == "reply_operation":
        return await _operation_view(session, notice, now)
    if notice.kind == "reply_delivery":
        return await delivery_view(
            session, notice.scope, notice.source_id, notice.locale
        )
    return await _recovery_view(session, notice)


async def _recovery_view(session: AsyncSession, notice: Notice) -> View | None:
    recovery_result = await load_recovery_notice_result(session, notice)
    if recovery_result is None:
        return None
    episode, account_alias = recovery_result
    label = "IMAP monitoring" if episode.operation == "imap" else "Email classification"
    if notice.kind == ONGOING:
        return View(
            f"{account_alias} · {label} is still failing ({episode.safe_reason}). "
            "Automatic retries are scheduled."
        )
    return View(
        f"{account_alias} · {label} recovered. The normal schedule has resumed."
    )


async def delivery_view(
    session: AsyncSession, scope: Scope, job_id: UUID, locale: str
) -> View | None:
    status = await load_reply_delivery_status(session, scope, job_id)
    return render_delivery_status(status, locale) if status is not None else None


def render_delivery_status(status: ReplyDeliveryStatus, locale: str) -> View:
    state = status.state
    if state is None:
        return View(
            local(
                locale,
                "Email delivery ended. Its details are unavailable.",
                "Zakończono wysyłkę e-mail. Szczegóły są niedostępne.",
            )
        )
    labels = {
        EmailState.QUEUED: "W kolejce",
        EmailState.CLAIMED: "W trakcie wysyłki",
        EmailState.PERMITTED: "W trakcie wysyłki",
        EmailState.ACCEPTED: "Serwer SMTP przyjął wiadomość",
        EmailState.FAILED: "Nie udało się wysłać wiadomości",
        EmailState.REVOKED: "Zmieniono uprawnienia do wysyłki",
        EmailState.EXPIRED: "Termin wysyłki upłynął",
        EmailState.UNCERTAIN: "Wynik wysyłki jest niepewny. Sprawdź skrzynkę",
    }
    return View(
        f"{status.account_alias}: {local(locale, LABELS[state], labels[state])}"
    )


def keyboard(result: Presentation) -> InlineKeyboardMarkup | None:
    if not result.buttons:
        return None
    return InlineKeyboardMarkup(
        [
            [InlineKeyboardButton(button.label, callback_data=button.token)]
            for button in result.buttons
        ]
    )


type NoticePost = Callable[[Scope, Presentation], Awaitable[int]]


def telegram_poster(bot: Bot) -> NoticePost:
    async def post(scope: Scope, presentation: Presentation) -> int:
        message = await bot.send_message(
            chat_id=scope.chat,
            text=presentation.text,
            reply_markup=keyboard(presentation),
            link_preview_options=LinkPreviewOptions(is_disabled=True),
        )
        if message.chat.id != scope.chat or not 0 < message.message_id <= 2**63 - 1:
            raise ValueError("Unverified Telegram acknowledgement")
        return message.message_id

    return post


async def deliver_one(
    store: PostgresResultNotifications,
    actor: int,
    bot_id: int,
    post: NoticePost,
    protected: tuple[str, ...] = (),
) -> bool:
    notice = await store.claim(actor, bot_id)
    if notice is None:
        return False

    async def render(
        session: AsyncSession, claim: Notice, now: datetime
    ) -> View | None:
        view = await render_notice(session, claim, now)
        if view is not None and any(
            secret and secret in view.text for secret in protected
        ):
            return View(
                local(
                    claim.locale,
                    "Result details are unavailable.",
                    "Szczegóły wyniku są niedostępne.",
                )
            )
        return view

    dispatch_presentation = await store.prepare(notice, render)
    if dispatch_presentation is None:
        return True
    message_id = None
    reason: str | None
    try:
        async with asyncio.timeout(12):
            message_id = await post(notice.scope, dispatch_presentation)
    except (BadRequest, Forbidden, RetryAfter):
        state, reason = "failed", "telegram_rejected"
    except (TelegramError, TimeoutError, ValueError):
        state, reason = "uncertain", "telegram_unverified"
    else:
        state, reason = "delivered", None
    await store.finish(notice, state, reason, message_id)
    LOG.info("notice=%s actor=%s result=%s", notice.id, notice.scope.actor, state)
    return True


async def notification_loop(
    store: PostgresResultNotifications,
    bot: Bot,
    actor: int,
    protected: tuple[str, ...],
    context: PostgresConversationContext | None,
) -> None:
    post = telegram_poster(bot)
    maintenance_at = 0.0
    while True:
        try:
            if context is not None and monotonic() >= maintenance_at:
                await context.expire()
                maintenance_at = monotonic() + 60
            if await deliver_one(store, actor, bot.id, post, protected):
                await asyncio.sleep(0)
                continue
        except SQLAlchemyError:
            LOG.warning("operation=notify_result result=database_unavailable")
        await asyncio.sleep(2)
