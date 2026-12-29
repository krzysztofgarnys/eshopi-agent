"""Deployment-owner interface for scoped capability category decisions."""

import argparse
import asyncio
import os
import sys
from typing import Literal, cast

from sqlalchemy.exc import SQLAlchemyError

from eshopi_agent.persistence.conversation.capability_gaps import PostgresCapabilityGaps
from eshopi_agent.persistence.database import database_url
from eshopi_agent.shared.capability_gaps import gap_description
from eshopi_agent.shared.conversation_views import Scope


async def run(args: argparse.Namespace) -> None:
    scope = Scope(actor=args.actor, chat=args.chat, bot=args.bot)
    if min(scope.actor, scope.chat, scope.bot) <= 0:
        raise ValueError("Invalid scope")
    async with PostgresCapabilityGaps(
        database_url(os.environ.get("ESHOPI_DATABASE_URL", ""))
    ) as store:
        if args.command == "list":
            for key, state, target, count in await store.list_categories(scope):
                if gap_description(key):
                    print(
                        key,
                        gap_description(key),
                        state,
                        target if target and gap_description(target) else "-",
                        count,
                        sep=" | ",
                    )
            return
        await store.review_category(
            scope,
            args.category,
            cast(Literal["approve", "reject", "merge"], args.command),
            getattr(args, "target", None),
        )
        print("Review decision recorded.")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("actor", "chat", "bot"):
        parser.add_argument("--" + name, type=int, required=True)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("list")
    for action in ("approve", "reject", "merge"):
        command = commands.add_parser(action)
        command.add_argument("category")
        if action == "merge":
            command.add_argument("target")
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    try:
        asyncio.run(run(parser.parse_args()))
    except ValueError as exc:
        raise SystemExit(str(exc)) from None
    except SQLAlchemyError:
        raise SystemExit(
            "Review unavailable. Check the owner connection and scope."
        ) from None


if __name__ == "__main__":
    main()
