"""Send scheduled notices and conversation results through Telegram."""

from collections.abc import Awaitable, Callable
from datetime import timedelta

from telegram import Bot, InlineKeyboardButton, InlineKeyboardMarkup, LinkPreviewOptions
from telegram.error import (
    BadRequest,
    Forbidden,
    InvalidToken,
    RetryAfter,
    TelegramError,
)

from eshopi_agent.shared.conversation_views import Presentation, Scope
from eshopi_agent.shared.delivery import DeliveryResult, Reason, ResultKind


class TelegramDelivery:
    def __init__(self, bot: Bot) -> None:
        self._bot = bot

    async def send(self, destination: int, text: str) -> DeliveryResult:
        try:
            message = await self._bot.send_message(
                chat_id=destination,
                text=text,
                link_preview_options=LinkPreviewOptions(is_disabled=True),
            )
        except RetryAfter as error:
            wait = error.retry_after
            delay = wait if isinstance(wait, timedelta) else timedelta(seconds=wait)
            return DeliveryResult(
                ResultKind.TEMPORARY, Reason.RATE_LIMITED, retry_after=delay
            )
        except (BadRequest, Forbidden, InvalidToken):
            return DeliveryResult(ResultKind.PERMANENT, Reason.REJECTED)
        except TelegramError:
            return DeliveryResult(ResultKind.UNCERTAIN, Reason.DELIVERY_UNKNOWN)
        message_id = message.message_id
        if type(message_id) is not int or not 0 < message_id <= 2**63 - 1:
            return DeliveryResult(ResultKind.UNCERTAIN, Reason.DELIVERY_UNKNOWN)
        return DeliveryResult(ResultKind.DELIVERED, reference=str(message_id))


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
