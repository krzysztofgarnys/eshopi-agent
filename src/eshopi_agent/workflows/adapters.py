"""Production adapters for the approved workflow skill contracts."""

from collections.abc import Mapping
from math import ceil

from sqlalchemy.ext.asyncio import AsyncSession

from eshopi_agent.persistence.tasks.task_commands import PostgresTaskStore
from eshopi_agent.shared.delivery import ResultKind
from eshopi_agent.shared.tasks import ReminderScope, StoreUnavailable
from eshopi_agent.worker.execution import ReminderSender, WorkerIdentity
from eshopi_agent.workflows.engine import StepHandler
from eshopi_agent.workflows.manual import private_scope
from eshopi_agent.workflows.skills import (
    Authorization,
    ContractModel,
    ExecutionContext,
    FormatCountsInputs,
    FormatCountsOutput,
    InventoryInputs,
    InventoryOutput,
    NotifyInputs,
    Outcome,
    SkillResult,
)


async def format_counts(
    inputs: ContractModel, context: ExecutionContext
) -> SkillResult:
    if not isinstance(inputs, FormatCountsInputs):
        return SkillResult(Outcome.FAILED)
    sections = [
        "\n".join(
            [section, *(f"{name}: {count}" for name, count in sorted(values.items()))]
        )
        for section, values in sorted(inputs.sections.items())
    ]
    text = "\n\n".join([inputs.title, *sections])
    try:
        output = FormatCountsOutput(text=text)
    except ValueError:
        return SkillResult(Outcome.FAILED)
    return SkillResult(Outcome.SUCCEEDED, {"text": output.text})


def notification_handler(
    sender: ReminderSender, protected: tuple[str, ...]
) -> StepHandler:
    def preflight(inputs: ContractModel) -> bool:
        return (
            isinstance(inputs, NotifyInputs)
            and bool(inputs.text.strip())
            and not any(value and value in inputs.text for value in protected)
        )

    async def notify(inputs: ContractModel, context: ExecutionContext) -> SkillResult:
        if (
            not isinstance(inputs, NotifyInputs)
            or not private_scope(context.scope)
            or not preflight(inputs)
        ):
            return SkillResult(Outcome.BLOCKED)
        result = await sender(context.scope.chat, inputs.text)
        if result.kind is ResultKind.DELIVERED:
            return SkillResult(Outcome.SUCCEEDED, {"delivered": True}, result.reference)
        if result.kind is ResultKind.TEMPORARY:
            return SkillResult(
                Outcome.TRANSIENT_NOT_APPLIED,
                retry_after_seconds=max(0, ceil(result.retry_after.total_seconds())),
            )
        if result.kind is ResultKind.PERMANENT:
            return SkillResult(Outcome.FAILED)
        return SkillResult(Outcome.UNCERTAIN)

    return StepHandler(notify, preflight=preflight)


def workflow_handlers(
    inventory_store: PostgresTaskStore,
    sender: ReminderSender,
    identity: WorkerIdentity,
    protected: tuple[str, ...],
) -> Mapping[tuple[str, int], StepHandler]:
    async def inventory(
        inputs: ContractModel, context: ExecutionContext
    ) -> SkillResult:
        if not isinstance(inputs, InventoryInputs):
            return SkillResult(Outcome.FAILED)
        scope = context.scope
        try:
            counts = await inventory_store.monitoring_counts(
                ReminderScope(scope.actor, scope.bot, scope.chat)
            )
        except StoreUnavailable:
            return SkillResult(Outcome.TRANSIENT_NOT_APPLIED)
        return SkillResult(
            Outcome.SUCCEEDED, InventoryOutput(sections=counts).model_dump(mode="json")
        )

    async def authorize_inventory(
        _session: AsyncSession,
        context: ExecutionContext,
        authorization: Authorization,
    ) -> bool:
        scope = context.scope
        return (
            private_scope(scope)
            and (scope.actor, scope.bot) == (identity.actor, identity.bot)
            and authorization
            == Authorization("read_monitoring_inventory", "deployment_scope")
        )

    async def authorize_notification(
        _session: AsyncSession,
        context: ExecutionContext,
        authorization: Authorization,
    ) -> bool:
        scope = context.scope
        return (
            private_scope(scope)
            and (scope.actor, scope.bot) == (identity.actor, identity.bot)
            and authorization
            == Authorization("send_workflow_notification", "private_chat")
        )

    notifier = notification_handler(sender, protected)
    return {
        ("email.monitoring_inventory", 1): StepHandler(inventory, authorize_inventory),
        ("reports.format_counts", 1): StepHandler(format_counts),
        ("telegram.notify", 1): StepHandler(
            notifier.invoke, authorize_notification, notifier.preflight
        ),
    }
