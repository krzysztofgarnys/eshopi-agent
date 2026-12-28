"""Policy and in-memory context for sequential, authorized conversations."""

from asyncio import timeout
from collections import deque
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Self

from eshopi_agent.bot.communication import reply_for
from eshopi_agent.shared.text_generation import (
    GenerationFailure,
    GenerationRequest,
    TextGenerator,
    TextMessage,
)

MAX_TEXT_LENGTH = 2000
DEFAULT_SYSTEM_PROMPT = (
    "You are eshopi-agent. Reply helpfully and concisely in plain text."
)
FALLBACK = "I couldn't generate a reply right now."
TOO_LONG = "That message is too long. Please shorten it."


@dataclass(frozen=True)
class LLMSettings:
    enabled: bool = False
    api_key: str = field(default="", repr=False)
    model: str = field(default="", repr=False)
    system_prompt: str = field(default=DEFAULT_SYSTEM_PROMPT, repr=False)

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> Self:
        prompt = env.get("ESHOPI_SYSTEM_PROMPT", "")
        return cls(
            enabled=env.get("ESHOPI_LLM_ENABLED", "").strip().lower() == "true",
            api_key=env.get("OPENAI_API_KEY", "").strip(),
            model=env.get("OPENAI_MODEL", "").strip(),
            system_prompt=prompt if prompt.strip() else DEFAULT_SYSTEM_PROMPT,
        )

    def contains_credential(self, text: str, telegram_token: str) -> bool:
        return any(
            secret and secret in text for secret in (self.api_key, telegram_token)
        )

    def is_valid(self, telegram_token: str) -> bool:
        return (
            bool(self.api_key and self.model and self.system_prompt.strip())
            and len(self.system_prompt) <= MAX_TEXT_LENGTH
            and not self.contains_credential(self.system_prompt, telegram_token)
            and not self.contains_credential(self.model, telegram_token)
        )


@dataclass(frozen=True)
class Turn:
    user_text: str = field(repr=False)
    assistant_text: str = field(repr=False)


@dataclass(frozen=True)
class PreparedReply:
    text: str = field(repr=False)
    outcome: str
    turn: Turn | None = None


class Conversation:
    def __init__(
        self, settings: LLMSettings, telegram_token: str, provider: TextGenerator | None
    ) -> None:
        self._settings = settings
        self._telegram_token = telegram_token
        self._provider = provider
        self._chat_id: int | None = None
        self._turns: deque[Turn] = deque(maxlen=6)

    @property
    def enabled(self) -> bool:
        return self._settings.enabled

    async def prepare(self, chat_id: int, text: str) -> PreparedReply:
        if not self.enabled:
            return PreparedReply(reply_for("text"), "disabled")
        if len(text) > MAX_TEXT_LENGTH:
            return PreparedReply(TOO_LONG, "input_too_long")
        if self._settings.contains_credential(text, self._telegram_token):
            return PreparedReply(FALLBACK, "credential_in_input")
        if self._provider is None or not self._settings.is_valid(self._telegram_token):
            return PreparedReply(FALLBACK, "invalid_configuration")

        text = text.strip()
        if chat_id != self._chat_id:
            self._turns.clear()
            self._chat_id = chat_id
        history = tuple(
            message
            for turn in self._turns
            for message in (
                TextMessage("user", turn.user_text),
                TextMessage("assistant", turn.assistant_text),
            )
        )
        request = GenerationRequest(
            self._settings.system_prompt, (*history, TextMessage("user", text))
        )
        try:
            async with timeout(request.deadline_seconds):
                result = await self._provider.generate(request)
        except TimeoutError:
            result = GenerationFailure.TIMEOUT
        if isinstance(result, GenerationFailure):
            return PreparedReply(FALLBACK, result.value)
        reply = result.strip()
        if not reply:
            return PreparedReply(FALLBACK, GenerationFailure.UNUSABLE_OUTPUT.value)
        if self._settings.contains_credential(reply, self._telegram_token):
            return PreparedReply(FALLBACK, "credential_in_output")
        if len(reply) > MAX_TEXT_LENGTH:
            reply = reply[: MAX_TEXT_LENGTH - 1] + "\u2026"
        return PreparedReply(reply, "generated", Turn(text, reply))

    def confirm(self, chat_id: int, reply: PreparedReply) -> None:
        if reply.turn is not None and chat_id == self._chat_id:
            self._turns.append(reply.turn)
