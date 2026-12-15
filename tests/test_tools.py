import asyncio
from collections.abc import Awaitable, Callable

import pytest
from pydantic import BaseModel

from eshopi_agent.bot.tools import (
    Approval,
    Intent,
    Prepared,
    Scope,
    Tool,
    ToolError,
    ToolExecutor,
    ToolRejected,
)


class Args(BaseModel, strict=True, extra="forbid"):
    value: int


def test_registry_reuses_dispatch_for_read_and_confirmed_write() -> None:
    scope = Scope(1, 2, 3)
    calls = []

    async def execute(received: Scope, args: BaseModel, key: str) -> int:
        assert received == scope
        assert isinstance(args, Args)
        calls.append(key)
        return args.value

    async def prepare(scope: Scope, args: BaseModel, text: str) -> Prepared:
        return Prepared(Intent("write", args.model_dump_json()), "fake")

    tools: tuple[Tool[int], ...] = (
        Tool("read", "read a value", Args, execute),
        Tool("write", "write a value", Args, execute, Args, prepare),
    )
    registry = ToolExecutor(tools, lambda actor, _: actor == scope)

    async def expect_error(
        operation: Callable[[], Awaitable[object]], error: ToolError
    ) -> None:
        with pytest.raises(ToolRejected) as caught:
            await operation()
        assert caught.value.error == error

    async def run() -> None:
        assert await registry.propose(scope, "read", '{"value":1}', "") == 1
        await expect_error(
            lambda: registry.propose(scope, "unknown", "{}", ""), ToolError.UNKNOWN
        )
        await expect_error(
            lambda: registry.propose(scope, "read", '{"value":true}', ""),
            ToolError.INVALID,
        )
        await expect_error(
            lambda: registry.propose(scope, "read", '{"value":1,"value":2}', ""),
            ToolError.INVALID,
        )
        await expect_error(
            lambda: registry.propose(Scope(4, 2, 3), "read", '{"value":1}', ""),
            ToolError.DENIED,
        )
        proposal = await registry.propose(scope, "write", '{"value":2}', "")
        assert isinstance(proposal, Prepared)
        assert calls == [""]
        await expect_error(
            lambda: registry.execute(
                scope, Approval(Scope(4, 2, 3), proposal.intent, "key")
            ),
            ToolError.DENIED,
        )
        await expect_error(
            lambda: registry.execute(
                scope, Approval(scope, Intent("read", '{"value":2}'), "key")
            ),
            ToolError.INVALID,
        )
        assert (
            await registry.execute(scope, Approval(scope, proposal.intent, "key")) == 2
        )

    asyncio.run(run())
    assert calls == ["", "key"]
