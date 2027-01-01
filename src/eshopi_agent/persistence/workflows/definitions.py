"""Owner publication and scoped reads of immutable workflow revisions."""

from dataclasses import dataclass
from hashlib import sha256
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from eshopi_agent.persistence.database import PostgresStore, database_now
from eshopi_agent.persistence.workflows.models import (
    WorkflowDefinitionRow,
    WorkflowRevisionRow,
)
from eshopi_agent.shared.conversation_views import Scope
from eshopi_agent.workflows.definitions import WorkflowDefinition, validate_document
from eshopi_agent.workflows.skills import WORKFLOW_SKILLS, SkillRegistry


@dataclass(frozen=True)
class RevisionReference:
    definition_id: UUID
    revision_id: UUID
    slug: str
    revision: int


@dataclass(frozen=True)
class StoredRevision:
    reference: RevisionReference
    definition: WorkflowDefinition


def _reference(row: WorkflowRevisionRow, slug: str) -> RevisionReference:
    return RevisionReference(row.definition_id, row.id, slug, row.revision)


class PostgresWorkflowDefinitions(PostgresStore):
    async def save_revision(
        self, scope: Scope, definition: WorkflowDefinition
    ) -> RevisionReference:
        """Publish the validated, normalized document and allocate its revision atomically."""
        definition = definition.revalidate()
        slug = definition.workflow.id
        document = definition.normalized()
        digest = sha256(definition.canonical_bytes()).hexdigest()
        match_definition = (
            WorkflowDefinitionRow.actor_id == scope.actor,
            WorkflowDefinitionRow.chat_id == scope.chat,
            WorkflowDefinitionRow.bot_id == scope.bot,
            WorkflowDefinitionRow.slug == slug,
        )
        async with self._session.begin() as session:
            now = await database_now(session)
            await session.execute(
                insert(WorkflowDefinitionRow)
                .values(
                    id=uuid4(),
                    actor_id=scope.actor,
                    chat_id=scope.chat,
                    bot_id=scope.bot,
                    slug=slug,
                    created_at=now,
                )
                .on_conflict_do_nothing(constraint="uq_workflow_definition_slug")
            )
            definition_id = (
                await session.execute(
                    select(WorkflowDefinitionRow.id)
                    .where(*match_definition)
                    .with_for_update()
                )
            ).scalar_one()
            current = (
                await session.execute(
                    select(WorkflowRevisionRow)
                    .where(WorkflowRevisionRow.definition_id == definition_id)
                    .order_by(WorkflowRevisionRow.revision.desc())
                    .limit(1)
                )
            ).scalar_one_or_none()
            if (
                current is not None
                and current.digest == digest
                and current.definition == document
            ):
                return _reference(current, slug)
            row = WorkflowRevisionRow(
                id=uuid4(),
                definition_id=definition_id,
                revision=1 if current is None else current.revision + 1,
                format_version=definition.format_version,
                definition=document,
                digest=digest,
                imported_at=await database_now(session),
            )
            session.add(row)
            return _reference(row, slug)

    async def load_revision(
        self,
        scope: Scope,
        slug: str,
        revision: int,
        registry: SkillRegistry = WORKFLOW_SKILLS,
    ) -> StoredRevision | None:
        async with self._session() as session:
            row = (
                await session.execute(
                    select(WorkflowRevisionRow)
                    .join(
                        WorkflowDefinitionRow,
                        WorkflowDefinitionRow.id == WorkflowRevisionRow.definition_id,
                    )
                    .where(
                        WorkflowDefinitionRow.actor_id == scope.actor,
                        WorkflowDefinitionRow.chat_id == scope.chat,
                        WorkflowDefinitionRow.bot_id == scope.bot,
                        WorkflowDefinitionRow.slug == slug,
                        WorkflowRevisionRow.revision == revision,
                    )
                )
            ).scalar_one_or_none()
            if row is None:
                return None
            return StoredRevision(
                _reference(row, slug),
                validate_document(row.definition, registry, row.format_version),
            )
