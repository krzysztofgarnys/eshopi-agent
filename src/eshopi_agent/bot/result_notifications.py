"""Render authorized email results and deliver them once through the existing Bot."""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from datetime import datetime
from time import monotonic
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession
from telegram import Bot, InlineKeyboardButton, InlineKeyboardMarkup, LinkPreviewOptions
from telegram.error import BadRequest, Forbidden, RetryAfter, TelegramError

from eshopi_agent.bot.conversation_context_repository import (
    PostgresConversationContext,
    Presentation,
    Target,
    View,
)
from eshopi_agent.bot.outbound_email_repository import _sender
from eshopi_agent.bot.result_notification_repository import (
    Notice,
    PostgresResultNotifications,
)
from eshopi_agent.bot.tools import Scope
from eshopi_agent.shared.conversational_replies import ResultNotificationRow
from eshopi_agent.shared.email_recovery import ONGOING, SUCCESS, matches
from eshopi_agent.shared.email_reply import (
    ReplyDraftPayloadRow,
    ReplyDraftRow,
    ReplyOperationRow,
    ReplyReferenceRow,
    ReplySourceColumns,
)
from eshopi_agent.shared.email_reply_authorization import active_grant, locked_source
from eshopi_agent.shared.outbound_email import LABELS, EmailState
from eshopi_agent.shared.rows import (
    EmailAccountRow,
    GrantRow,
    OutboundJobRow,
    RecoveryEpisodeRow,
    TaskRow,
    lock_email_account,
)

LOG = logging.getLogger(__name__)


def local(locale: str, english: str, polish: str) -> str:
    return polish if locale == "pl" else english


def same_scope(row: ReplySourceColumns, scope: Scope) -> bool:
    return (row.actor_id, row.chat_id, row.bot_id) == (
        scope.actor,
        scope.chat,
        scope.bot,
    )


async def entitled(
    session: AsyncSession,
    row: ReplySourceColumns,
    scope: Scope,
    uidvalidity: int | None,
    grant_id: UUID | None = None,
) -> bool:
    return (
        same_scope(row, scope)
        and await locked_source(session, row, uidvalidity) is not None
        and (grant_id is None or await active_grant(session, row, grant_id) is not None)
    )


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
    row = await session.get(ReplyOperationRow, notice.source_id)
    if row is None or not same_scope(row, notice.scope):
        return None
    if not await entitled(
        session, row, notice.scope, row.uidvalidity, row.reply_ai_grant_id
    ):
        return unknown
    alias = await session.scalar(
        select(EmailAccountRow.alias).where(EmailAccountRow.id == row.account_id)
    )
    if row.state != "completed":
        if row.state == "expired":
            description = local(
                locale, "Email request expired.", "Żądanie e-mail wygasło."
            )
        elif row.safe_reason in {"draft_unavailable", "generation_unavailable"}:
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
        return View(f"{alias}: {description}")
    if row.kind == "discover":
        refs = (
            await session.scalars(
                select(ReplyReferenceRow)
                .where(
                    ReplyReferenceRow.operation_id == row.id,
                    ReplyReferenceRow.expires_at > now,
                    ReplyReferenceRow.actor_id == notice.scope.actor,
                    ReplyReferenceRow.chat_id == notice.scope.chat,
                    ReplyReferenceRow.bot_id == notice.scope.bot,
                    ReplyReferenceRow.account_id == row.account_id,
                )
                .order_by(ReplyReferenceRow.uid.desc())
                .limit(10)
            )
        ).all()
        if not refs:
            return View(
                f"{alias}: "
                + local(
                    locale,
                    "No current messages to show.",
                    "Brak aktualnych wiadomości do wyświetlenia.",
                )
            )
        targets = tuple(Target("email", ref.id) for ref in refs)
        heading = local(locale, "Recent email in", "Ostatnie e-maile na koncie")
        lines = [
            f"{i}. {ref.subject or local(locale, '(no subject)', '(bez tematu)')}"
            for i, ref in enumerate(refs, 1)
        ]
        label = local(locale, "Reply to", "Odpowiedz na")
        actions = tuple(
            (f"{label} {i}", "draft", target) for i, target in enumerate(targets, 1)
        )
        return View(
            f"{heading} {alias}\n" + "\n".join(lines),
            targets,
            actions,
            min(ref.expires_at for ref in refs),
        )
    draft = await session.get(ReplyDraftRow, row.draft_id) if row.draft_id else None
    if (
        draft is None
        or not same_scope(draft, notice.scope)
        or draft.account_id != row.account_id
    ):
        return unknown
    await session.refresh(draft, with_for_update=True)
    if (
        draft.state != "open"
        or draft.revision != row.result_draft_revision
        or draft.expires_at <= now
        or draft.reply_ai_grant_id != row.reply_ai_grant_id
    ):
        return View(
            f"{alias}: "
            + local(
                locale,
                "The draft changed. Ask to show the current reply.",
                "Wersja robocza zmieniła się. Poproś o pokazanie aktualnej odpowiedzi.",
            )
        )
    payload = await session.get(ReplyDraftPayloadRow, draft.id)
    if payload is None:
        return unknown
    sender = await _sender(session, account_id=draft.account_id)
    view = draft_view(draft, payload, locale, sender.from_address if sender else None)
    return View(f"{alias} · {view.text}", view.targets, view.actions, view.deadline)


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
    episode = await session.get(RecoveryEpisodeRow, notice.source_id)
    if episode is None or (episode.actor_id, episode.chat_id, episode.bot_id) != (
        notice.scope.actor,
        notice.scope.chat,
        notice.scope.bot,
    ):
        return None
    task = await session.get(TaskRow, episode.task_id, with_for_update=True)
    grant = await session.get(GrantRow, episode.task_id, with_for_update=True)
    account = await lock_email_account(session, episode.account_id)
    await session.refresh(episode)
    if (
        task is None
        or grant is None
        or account is None
        or not matches(episode, task, grant, account)
    ):
        return None
    label = "IMAP monitoring" if episode.operation == "imap" else "Email classification"
    if notice.kind == ONGOING and episode.state == "active":
        return View(
            f"{account.alias} · {label} is still failing ({episode.safe_reason}). "
            "Automatic retries are scheduled."
        )
    if notice.kind == SUCCESS and episode.state == "recovered":
        delivered = await session.scalar(
            select(ResultNotificationRow.id).where(
                ResultNotificationRow.source_id == episode.id,
                ResultNotificationRow.source_kind == ONGOING,
                ResultNotificationRow.state == "delivered",
            )
        )
        if delivered is not None:
            return View(
                f"{account.alias} · {label} recovered. The normal schedule has resumed."
            )
    return None


async def delivery_view(
    session: AsyncSession,
    scope: Scope,
    job_id: UUID,
    locale: str,
) -> View | None:
    job = (
        await session.execute(
            select(
                OutboundJobRow.reply_draft_id,
                OutboundJobRow.state,
            ).where(
                OutboundJobRow.id == job_id,
                OutboundJobRow.actor_id == scope.actor,
                OutboundJobRow.chat_id == scope.chat,
                OutboundJobRow.bot_id == scope.bot,
            )
        )
    ).one_or_none()
    if job is None or job.reply_draft_id is None:
        return None
    draft = await session.get(ReplyDraftRow, job.reply_draft_id)
    if (
        draft is None
        or not await entitled(
            session, draft, scope, draft.uidvalidity, draft.reply_ai_grant_id
        )
        or await _sender(session, account_id=draft.account_id) is None
    ):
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
    state = EmailState(job.state)
    alias = await session.scalar(
        select(EmailAccountRow.alias).where(EmailAccountRow.id == draft.account_id)
    )
    return View(f"{alias}: {local(locale, LABELS[state], labels[state])}")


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

    result = await store.prepare(notice, render)
    if result is None:
        return True
    message_id = None
    reason: str | None
    try:
        async with asyncio.timeout(12):
            message_id = await post(notice.scope, result)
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
