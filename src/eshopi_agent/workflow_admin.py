"""Protected deployment-owner entry point for importing a workflow definition."""

import argparse
import asyncio
import logging
import os
import sys
from collections.abc import Mapping
from pathlib import Path

from sqlalchemy.exc import SQLAlchemyError

from eshopi_agent.integrations.telegram_identity import telegram_identity
from eshopi_agent.persistence.database import database_url
from eshopi_agent.persistence.workflows.definitions import (
    PostgresWorkflowDefinitions,
    RevisionReference,
)
from eshopi_agent.shared.conversation_views import Scope
from eshopi_agent.workflows.definitions import (
    MAX_SOURCE_BYTES,
    DefinitionError,
    parse_definition,
)

logger = logging.getLogger(__name__)


def _owner_scope(profile: Mapping[str, str], requested: Scope) -> str:
    try:
        token, authorized_actor = telegram_identity(profile)
        bot_id = int(token.partition(":")[0])
    except ValueError:
        raise DefinitionError("operator_profile_unavailable") from None
    if not 0 < bot_id <= 2**63 - 1 or requested != Scope(
        authorized_actor, authorized_actor, bot_id
    ):
        raise DefinitionError("scope_denied")
    return token


def _protected_values(profile: Mapping[str, str], token: str) -> tuple[str, ...]:
    protected = [token]
    for name, value in profile.items():
        if value and name.endswith(
            ("_KEY", "_TOKEN", "_PASSWORD", "_SECRET", "_DATABASE_URL", "_DSN")
        ):
            protected.append(value)
        if value and name.endswith(("_DATABASE_URL", "_DSN")):
            try:
                password = database_url(value).password
            except ValueError:
                continue
            if password:
                protected.append(password)
    return tuple(protected)


async def import_workflow(
    path: Path,
    scope: Scope,
    profile: Mapping[str, str],
    store: PostgresWorkflowDefinitions,
) -> RevisionReference:
    token = _owner_scope(profile, scope)
    try:
        with path.open("rb") as source:
            raw = source.read(MAX_SOURCE_BYTES + 1)
    except OSError:
        raise DefinitionError("source_unavailable") from None
    definition = parse_definition(raw, protected=_protected_values(profile, token))
    return await store.save_revision(scope, definition)


async def _run(args: argparse.Namespace) -> None:
    scope = Scope(args.actor, args.chat, args.bot)
    async with PostgresWorkflowDefinitions(
        database_url(os.environ.get("ESHOPI_DATABASE_URL", ""))
    ) as store:
        imported = await import_workflow(args.source, scope, os.environ, store)
    logger.info(
        "workflow_import accepted actor=%d bot=%d definition=%s revision=%d",
        scope.actor,
        scope.bot,
        imported.definition_id,
        imported.revision,
    )
    print(f"{imported.slug}@{imported.revision}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    importer = commands.add_parser("import")
    for identifier in ("actor", "chat", "bot"):
        importer.add_argument("--" + identifier, required=True, type=int)
    importer.add_argument("source", type=Path)
    args = parser.parse_args()
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s"
    )
    try:
        asyncio.run(
            _run(args),
            loop_factory=asyncio.SelectorEventLoop if sys.platform == "win32" else None,
        )
    except DefinitionError as exc:
        logger.info(
            "workflow_import rejected actor=%d bot=%d reason=%s",
            args.actor,
            args.bot,
            exc.code,
        )
        raise SystemExit(str(exc)) from None
    except (ValueError, SQLAlchemyError):
        logger.info("workflow_import unavailable actor=%d bot=%d", args.actor, args.bot)
        raise SystemExit(
            "Workflow import unavailable. Check the owner profile and database schema."
        ) from None


if __name__ == "__main__":
    main()
