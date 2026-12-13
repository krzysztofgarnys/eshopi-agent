"""OpenAI Responses API adapter for stateless plain-text generation."""

from typing import Self

from openai import APITimeoutError, AsyncOpenAI, DefaultAsyncHttpxClient, OpenAIError
from openai.types.responses import ResponseInputParam

from eshopi_agent.llm import GenerationFailure, GenerationRequest

OPENAI_ENDPOINT = "https://api.openai.com/v1"
MAX_OUTPUT_TOKENS = 512


class OpenAITextGenerator:
    def __init__(self, api_key: str, model: str) -> None:
        self._model = model
        self._client = AsyncOpenAI(
            api_key=api_key,
            base_url=OPENAI_ENDPOINT,
            max_retries=0,
            http_client=DefaultAsyncHttpxClient(
                follow_redirects=False, trust_env=False
            ),
        )

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self._client.close()

    async def generate(self, request: GenerationRequest) -> str | GenerationFailure:
        messages: ResponseInputParam = [
            {"role": message.role, "content": message.text}
            for message in request.messages
        ]
        try:
            response = await self._client.responses.create(
                model=self._model,
                instructions=request.system_prompt,
                input=messages,
                max_output_tokens=MAX_OUTPUT_TOKENS,
                store=False,
                timeout=request.deadline_seconds,
            )
        except APITimeoutError:
            return GenerationFailure.TIMEOUT
        except (OpenAIError, ValueError):
            return GenerationFailure.PROVIDER_ERROR

        if response.status != "completed" or not response.output_text.strip():
            return GenerationFailure.UNUSABLE_OUTPUT
        return response.output_text
