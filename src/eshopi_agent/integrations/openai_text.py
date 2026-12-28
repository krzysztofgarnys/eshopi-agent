"""OpenAI Responses API adapter for stateless plain-text generation."""

from typing import Self

from openai import APITimeoutError, AsyncOpenAI, DefaultAsyncHttpxClient, OpenAIError
from openai.types.responses import ResponseInputParam, ToolParam

from eshopi_agent.shared.text_generation import (
    FunctionDefinition,
    FunctionProposal,
    GenerationFailure,
    GenerationRequest,
)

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

    async def generate(
        self, request: GenerationRequest, *, strict_text: bool = False
    ) -> str | GenerationFailure:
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
        if strict_text:
            parts = [
                part
                for item in response.output
                if item.type == "message" and item.status == "completed"
                for part in item.content
            ]
            if (
                any(
                    item.type not in {"message", "reasoning"}
                    for item in response.output
                )
                or len(parts) != 1
                or parts[0].type != "output_text"
            ):
                return GenerationFailure.UNUSABLE_OUTPUT
        return response.output_text

    async def propose(
        self, request: GenerationRequest, definitions: tuple[FunctionDefinition, ...]
    ) -> FunctionProposal | GenerationFailure | None:
        messages: ResponseInputParam = [
            {"role": message.role, "content": message.text}
            for message in request.messages
        ]
        tools: list[ToolParam] = [
            {
                "type": "function",
                "name": item.name,
                "description": item.description,
                "parameters": item.parameters,
                "strict": True,
            }
            for item in definitions
        ]
        try:
            response = await self._client.responses.create(
                model=self._model,
                instructions=request.system_prompt,
                input=messages,
                tools=tools,
                tool_choice="auto",
                parallel_tool_calls=False,
                max_output_tokens=MAX_OUTPUT_TOKENS,
                store=False,
                timeout=request.deadline_seconds,
            )
        except APITimeoutError:
            return GenerationFailure.TIMEOUT
        except (OpenAIError, ValueError):
            return GenerationFailure.PROVIDER_ERROR

        if response.status != "completed":
            return GenerationFailure.UNUSABLE_OUTPUT
        calls = [item for item in response.output if item.type == "function_call"]
        if len(calls) > 1:
            return GenerationFailure.UNUSABLE_OUTPUT
        if not calls:
            return None
        call = calls[0]
        if (
            not call.name
            or not call.arguments
            or call.status not in (None, "completed")
        ):
            return GenerationFailure.UNUSABLE_OUTPUT
        return FunctionProposal(call.name, call.arguments)
