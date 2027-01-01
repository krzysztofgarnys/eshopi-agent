"""Disposable 0016 rows, independent checked connections and deterministic probes."""

import json
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from uuid import UUID, uuid4

from sqlalchemy import Connection, create_engine
from sqlalchemy.engine import URL

from eshopi_agent.persistence.database import CONNECT_ARGS
from eshopi_agent.workflows.definitions import parse_definition
from tests.fixtures.email_monitoring import check_pool
from tests.test_workflow_definitions import workflow_yaml

BASE = "0016_workflow_engine"
HEAD = "0017_parameterized_workflows"


@dataclass
class ProviderProbe:
    now: datetime = datetime(2026, 1, 1, tzinfo=UTC)
    calls: int = 0

    def advance(self, seconds: int) -> None:
        self.now += timedelta(seconds=seconds)

    def submit(self) -> datetime:
        self.calls += 1
        return self.now


@contextmanager
def session(url: URL, role: str | None = None) -> Iterator[Connection]:
    options = url.query["options"]
    assert isinstance(options, str)
    if role:
        options += f" -c role={role}"
    pool = create_engine(
        url, connect_args={**CONNECT_ARGS, "options": options}, hide_parameters=True
    )
    check_pool(pool, url, role)
    try:
        with pool.begin() as connection:
            yield connection
    finally:
        pool.dispose()


def seed_monitor(
    c: Connection,
    account: UUID,
    actor: int,
    *,
    paused: bool = False,
    namespace: int = 7,
) -> UUID:
    task, grant, occurrence, batch = (uuid4() for _ in range(4))
    c.exec_driver_sql(
        """INSERT INTO tasks(id,owner_id,task_type,email_account_id,name,frequency,interval_minutes,state)
        VALUES (%s,%s,'email_monitor',%s,'Monitor','interval',5,%s)""",
        (task, actor, account, "paused" if paused else "enabled"),
    )
    c.exec_driver_sql(
        """INSERT INTO reminder_delivery_grants(task_id,id,actor_id,chat_id,bot_id,action,email_account_id,account_generation,authorized_at)
        VALUES (%s,%s,%s,%s,7,'email_classify_notify',%s,1,now())""",
        (task, grant, actor, actor, account),
    )
    c.exec_driver_sql(
        """INSERT INTO scheduled_occurrences(id,task_id,task_type,grant_id,actor_id,due_at,status,ready_at,updated_at)
        VALUES (%s,%s,'email_monitor',%s,%s,now(),'ready',now(),now())""",
        (occurrence, task, grant, actor),
    )
    c.exec_driver_sql(
        """INSERT INTO mailbox_sync_state(task_id,account_id,mailbox,uidvalidity,scanned_through,revision,updated_at)
        VALUES (%s,%s,'INBOX',%s,44,3,now())""",
        (task, account, namespace),
    )
    c.exec_driver_sql(
        """INSERT INTO mail_notification_batches(id,task_id,account_id,originating_occurrence_id,classification_grant_id,
        uidvalidity,scan_from,scan_through,message_count,pending_uids,status,attempt_count,updated_at)
        VALUES (%s,%s,%s,%s,%s,%s,43,44,2,ARRAY[43,44],'pending',0,now())""",
        (batch, task, account, occurrence, grant, namespace),
    )
    c.exec_driver_sql(
        """INSERT INTO email_classifications(task_id,account_id,uidvalidity,uid,batch_id,status,attempt_count)
        VALUES (%s,%s,%s,43,%s,'pending',0)""",
        (task, account, namespace, batch),
    )
    return task


def populate(c: Connection) -> int:
    """Use only the historical column set, even after changing the live mapper."""
    actor = uuid4().int % (2**60) + 1
    for alias in ("shop", "support"):
        account = uuid4()
        c.exec_driver_sql(
            "INSERT INTO email_accounts VALUES (%s,%s,'example.test',993,%s,true,1)",
            (account, alias, alias),
        )
        seed_monitor(c, account, actor)
    workflow = parse_definition(workflow_yaml())
    definition, revision, task, grant, run = (uuid4() for _ in range(5))
    c.exec_driver_sql(
        "INSERT INTO workflow_definitions (id,actor_id,chat_id,bot_id,slug,created_at) VALUES (%s,%s,%s,7,'daily-report',now())",
        (definition, actor, actor),
    )
    c.exec_driver_sql(
        """INSERT INTO workflow_definition_revisions(id,definition_id,revision,format_version,definition,digest,imported_at)
        VALUES (%s,%s,1,1,%s,%s,now())""",
        (
            revision,
            definition,
            json.dumps(workflow.normalized()),
            sha256(workflow.canonical_bytes()).hexdigest(),
        ),
    )
    c.exec_driver_sql(
        "INSERT INTO mutation_receipts(delivery_key) VALUES ('baseline'),('discover')"
    )
    c.exec_driver_sql(
        """INSERT INTO tasks(id,owner_id,task_type,name,frequency,interval_minutes,state)
        VALUES (%s,%s,'workflow','Test','interval',5,'enabled')""",
        (task, actor),
    )
    c.exec_driver_sql(
        """INSERT INTO reminder_delivery_grants(task_id,id,actor_id,chat_id,bot_id,action,authorized_at)
        VALUES (%s,%s,%s,%s,7,'run_workflow',now())""",
        (task, grant, actor, actor),
    )
    c.exec_driver_sql(
        """INSERT INTO workflow_schedule_bindings(task_id,definition_id,revision_id,grant_id,approved_actions)
        VALUES (%s,%s,%s,%s,'[]')""",
        (task, definition, revision, grant),
    )
    c.exec_driver_sql(
        """INSERT INTO workflow_runs(id,definition_id,revision_id,actor_id,chat_id,bot_id,trigger_kind,manual_delivery_key,approved_actions,status,created_at,updated_at)
        VALUES (%s,%s,%s,%s,%s,7,'manual','baseline','[]','queued',now(),now())""",
        (run, definition, revision, actor, actor),
    )
    c.exec_driver_sql(
        """INSERT INTO workflow_step_runs(run_id,position,step_id,skill_id,contract_version,status,attempt_count,created_at,updated_at)
        VALUES (%s,1,'step','telegram.notify',1,'pending',0,now(),now())""",
        (run,),
    )
    c.commit()
    return actor
