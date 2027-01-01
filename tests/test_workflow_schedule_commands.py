import asyncio
from unittest.mock import MagicMock
from uuid import uuid4

from eshopi_agent.bot.task_confirmation import Confirmation, Origin
from eshopi_agent.bot.workflows import WorkflowCommands
from eshopi_agent.persistence.workflows.schedules import PostgresWorkflowSchedules
from eshopi_agent.workflows.schedule import parse_cadence
from tests.test_workflow_run_repository import KEY, SCOPE


def test_uuid_commands_split_only_after_complete_cadence() -> None:
    async def verify() -> None:
        schedules = MagicMock(spec=PostgresWorkflowSchedules)
        schedules.prepare_schedule.return_value = None
        schedules.prepare_pause.return_value = None
        commands = WorkflowCommands(MagicMock(), Confirmation(lambda: 100), schedules)
        origin = Origin(SCOPE, KEY, 100)
        task = uuid4()
        for cadence in ("weekly 3 08:00 UTC", "daily 08:00 UTC", "interval 10"):
            result = await commands.command(
                origin,
                f"/workflow_schedule schedule:{task} stock@1 {cadence} limit=3 limit=2",
                1,
            )
            assert "/confirm" not in result.text
            schedules.prepare_schedule.assert_awaited_with(
                SCOPE, "stock", 1, parse_cadence(cadence), ["limit=3", "limit=2"], task
            )
        for ref in ("stock", f"schedule:{task}"):
            await commands.command(origin, f"/workflow_pause {ref}", 1)
            schedules.prepare_pause.assert_awaited_with(SCOPE, ref)
        schedules.apply.assert_not_awaited()

    asyncio.run(verify())
