from uuid import uuid4

import pytest
from sqlalchemy import Connection, inspect, select, update
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session

from alembic import command
from eshopi_agent.persistence.email.mailbox_models import EmailCoverageIntervalRow
from eshopi_agent.persistence.email.monitoring_models import EmailClassificationRow
from tests.fixtures.email_monitoring import isolated_database
from tests.fixtures.feature018 import BASE, HEAD, populate, seed_monitor, session

pytestmark = pytest.mark.postgres


def test_empty_round_trip() -> None:
    with isolated_database() as (_, c, config):
        assert (
            c.exec_driver_sql("SELECT version_num FROM alembic_version").scalar_one()
            == HEAD
        )
        c.commit()
        command.check(config)
        c.commit()
        command.downgrade(config, BASE)
        assert not inspect(c).has_table("email_message_sources")
        assert inspect(c).get_pk_constraint("email_classifications")[
            "constrained_columns"
        ] == ["task_id", "account_id", "uidvalidity", "uid"]
        c.commit()
        command.upgrade(config, HEAD)
        command.check(config)


def seed_reply(c: Connection) -> None:
    c.exec_driver_sql("""INSERT INTO email_reply_operations
        (id,actor_id,chat_id,bot_id,account_id,account_generation,mailbox,task_id,monitor_grant_id,receipt_key,kind,state,created_at,eligible_until)
        SELECT gen_random_uuid(),actor_id,chat_id,bot_id,email_account_id,1,'INBOX',task_id,id,'discover','discover','queued',now(),now()+interval '1 hour'
        FROM reminder_delivery_grants WHERE email_account_id IS NOT NULL LIMIT 1""")
    c.exec_driver_sql("""INSERT INTO email_reply_ai_grants(id,actor_id,chat_id,bot_id,account_id,account_generation,mailbox,activated_at)
        SELECT gen_random_uuid(),actor_id,chat_id,bot_id,account_id,1,'INBOX',now() FROM email_reply_operations""")
    c.exec_driver_sql("""INSERT INTO email_reply_drafts
        (id,actor_id,chat_id,bot_id,account_id,account_generation,mailbox,task_id,monitor_grant_id,uidvalidity,uid,reply_ai_grant_id,revision,state,created_at,updated_at,expires_at)
        SELECT gen_random_uuid(),o.actor_id,o.chat_id,o.bot_id,o.account_id,1,'INBOX',task_id,monitor_grant_id,7,44,g.id,1,'open',now(),now(),now()+interval '1 day'
        FROM email_reply_operations o JOIN email_reply_ai_grants g USING(account_id)""")


def test_populated_upgrade_preserves_every_original_column_and_pending_work() -> None:
    with isolated_database(BASE) as (_, c, config):
        actor = populate(c)
        seed_reply(c)
        shop = c.exec_driver_sql(
            "SELECT id FROM email_accounts WHERE alias='shop'"
        ).scalar_one()
        seed_monitor(c, shop, actor, paused=True)
        seed_monitor(c, shop, actor, paused=True, namespace=8)
        c.exec_driver_sql("""UPDATE email_classifications SET status='classified',category='important',finished_at=now(),
            summary='safe',summary_expires_at=now()+ interval '1 day' WHERE task_id IN (SELECT id FROM tasks WHERE state='paused')""")
        c.exec_driver_sql("""UPDATE mail_notification_batches SET status='uncertain',reason='unknown',pending_uids=NULL,attempt_count=1,first_dispatch_at=now()
            WHERE task_id IN (SELECT id FROM tasks WHERE state='paused')""")
        c.exec_driver_sql(
            """UPDATE email_classifications SET status='submitting',attempt_count=1,attempt_token=gen_random_uuid(),first_attempt_at=now()
            WHERE account_id<>%s""",
            (shop,),
        )
        tables = "email_classifications mailbox_sync_state mail_notification_batches reminder_delivery_grants workflow_runs workflow_step_runs workflow_definition_revisions mutation_receipts email_reply_operations email_reply_drafts email_reply_ai_grants".split()
        before = {
            t: c.exec_driver_sql(f"SELECT * FROM {t} ORDER BY 1").all() for t in tables
        }
        c.commit()
        command.upgrade(config, HEAD)
        for t, rows in before.items():
            columns = ",".join(rows[0]._mapping.keys())
            assert (
                c.exec_driver_sql(f"SELECT {columns} FROM {t} ORDER BY 1").all() == rows
            )
        assert (
            c.exec_driver_sql(
                "SELECT count(*) FROM workflow_schedule_approvals WHERE legacy_backfill AND delivery_key IS NULL"
            ).scalar_one()
            == 1
        )
        assert c.exec_driver_sql(
            "SELECT trigger_instant=created_at AND effective_parameters='{}' FROM workflow_runs"
        ).scalar_one()
        assert (
            c.exec_driver_sql(
                "SELECT count(*) FROM email_message_sources WHERE received_at IS NOT NULL"
            ).scalar_one()
            == 0
        )
        assert (
            c.exec_driver_sql(
                "SELECT count(*) FROM email_coverage_intervals WHERE coverage_state='unknown'"
            ).scalar_one()
            >= 2
        )
        assert (
            c.exec_driver_sql(
                "SELECT continuity_state FROM mailbox_folder_sync WHERE account_id=%s",
                (shop,),
            ).scalar_one()
            == "held"
        )
        assert c.exec_driver_sql(
            "SELECT scanned_through,uidvalidity,writer_type FROM mailbox_folder_sync WHERE account_id<>%s",
            (shop,),
        ).one() == (44, 7, "monitor")
        assert (
            c.exec_driver_sql(
                "SELECT count(*) FROM email_classifications WHERE account_id=%s AND uidvalidity=7 AND canonical",
                (shop,),
            ).scalar_one()
            == 0
        )
        assert c.exec_driver_sql(
            "SELECT source_id IS NULL FROM email_reply_operations"
        ).scalar_one()
        assert c.exec_driver_sql(
            "SELECT source_id IS NOT NULL FROM email_reply_drafts"
        ).scalar_one()
        assert (
            c.exec_driver_sql(
                "SELECT count(*) FROM email_notice_items WHERE state='uncertain'"
            ).scalar_one()
            == 2
        )
        for invalid in (
            "period_start='-infinity'",
            "period_end='infinity'",
            "coverage_state='complete',period_start=NULL",
        ):
            with pytest.raises(IntegrityError) as error, c.begin_nested():
                c.exec_driver_sql(f"UPDATE email_coverage_intervals SET {invalid}")
            assert getattr(error.value.orig, "sqlstate", None) == "23514"
        with Session(c) as db:
            intervals = db.scalars(select(EmailCoverageIntervalRow)).all()
            assert intervals and all(
                i.period_start is None and i.period_end.tzinfo for i in intervals
            )
            items = db.scalars(select(EmailClassificationRow)).all()
            assert len({item.result_id for item in items}) == 4
            row = next(i for i in items if i.attempt_token)
            assert db.get(EmailClassificationRow, row.result_id) is row
            locked = db.scalar(
                select(EmailClassificationRow)
                .filter_by(
                    task_id=row.task_id,
                    account_id=row.account_id,
                    uidvalidity=7,
                    uid=43,
                    batch_id=row.batch_id,
                )
                .with_for_update()
            )
            assert locked is row and row.canonical
            db.execute(
                update(EmailClassificationRow)
                .where(EmailClassificationRow.attempt_token == row.attempt_token)
                .values(
                    status="unclassified",
                    attempt_token=None,
                    finished_at=row.first_attempt_at,
                )
            )
            db.commit()
        c.commit()
        with pytest.raises((RuntimeError, DBAPIError), match="loss"):
            command.downgrade(config, BASE)
        c.rollback()
        assert (
            c.exec_driver_sql("SELECT version_num FROM alembic_version").scalar_one()
            == HEAD
        )


def test_orphan_aborts_before_key_replacement() -> None:
    with isolated_database(BASE) as (_, c, config):
        populate(c)
        c.exec_driver_sql("UPDATE email_classifications SET task_id=gen_random_uuid()")
        c.commit()
        with pytest.raises((DBAPIError, RuntimeError), match="orphan"):
            command.upgrade(config, HEAD)
        c.rollback()
        assert (
            c.exec_driver_sql("SELECT version_num FROM alembic_version").scalar_one()
            == BASE
        )
        assert (
            len(
                inspect(c).get_pk_constraint("email_classifications")[
                    "constrained_columns"
                ]
            )
            == 4
        )
        assert (
            c.exec_driver_sql("SELECT count(*) FROM email_classifications").scalar_one()
            == 2
        )
        assert not inspect(c).has_table("email_message_sources")


def test_workflow_and_legacy_results_coexist_without_aliasing() -> None:
    with isolated_database(BASE) as (_, c, config):
        populate(c)
        c.commit()
        command.upgrade(config, HEAD)
        source, account = c.exec_driver_sql(
            "SELECT id,account_id FROM email_message_sources WHERE uid=44 LIMIT 1"
        ).one()
        grant, batch = uuid4(), uuid4()
        c.exec_driver_sql(
            """INSERT INTO email_mailbox_grants(id,actor_id,chat_id,bot_id,account_id,account_generation,folder,action,activated_at)
            SELECT %s,actor_id,chat_id,bot_id,%s,1,'INBOX','read',now() FROM workflow_runs""",
            (grant, account),
        )
        c.exec_driver_sql(
            """INSERT INTO email_processing_batches(id,run_id,producing_step,account_id,folder,actor_id,chat_id,bot_id,grant_generation,purpose,stage,selected_at,selection_limit)
            SELECT %s,id,1,%s,'INBOX',actor_id,chat_id,bot_id,%s,'classification','fetched',now(),50 FROM workflow_runs""",
            (batch, account, grant),
        )
        c.exec_driver_sql(
            """INSERT INTO email_processing_items(batch_id,source_id,ordinal,disposition,purpose,threshold_key,stage_evidence)
            VALUES (%s,%s,1,'pending','classification',0,'{}')""",
            (batch, source),
        )
        with pytest.raises(IntegrityError), c.begin_nested():
            c.exec_driver_sql(
                """INSERT INTO email_processing_items(batch_id,source_id,ordinal,disposition,purpose,threshold_key,stage_evidence)
                SELECT %s,id,2,'pending','classification',0,'{}' FROM email_message_sources WHERE account_id<>%s LIMIT 1""",
                (batch, account),
            )
        with pytest.raises(IntegrityError), c.begin_nested():
            c.exec_driver_sql(
                """INSERT INTO email_processing_items(batch_id,source_id,ordinal,disposition,purpose,threshold_key,stage_evidence)
                SELECT %s,id,51,'pending','classification',0,'{}' FROM email_message_sources WHERE account_id=%s AND uid=43""",
                (batch, account),
            )
        with Session(c) as db:
            item = EmailClassificationRow(
                account_id=account,
                uid=44,
                uidvalidity=7,
                processing_batch_id=batch,
                source_id=source,
                canonical=True,
                status="pending",
                attempt_count=0,
            )
            db.add(item)
            db.flush()
            assert db.get(EmailClassificationRow, item.result_id) is item
            assert item.task_id is None and item.batch_id is None
            with pytest.raises(IntegrityError), db.begin_nested():
                db.add(
                    EmailClassificationRow(
                        account_id=account,
                        uid=44,
                        uidvalidity=7,
                        processing_batch_id=batch,
                        source_id=source,
                        canonical=True,
                        status="pending",
                        attempt_count=0,
                    )
                )
                db.flush()


def test_legacy_delivery_evidence_and_equivalent_duplicates() -> None:
    with isolated_database(BASE) as (_, c, config):
        actor = populate(c)
        shop = c.exec_driver_sql(
            "SELECT id FROM email_accounts WHERE alias='shop'"
        ).scalar_one()
        seed_monitor(c, shop, actor, paused=True)
        c.exec_driver_sql("""UPDATE email_classifications SET status='classified', category='requires_response',
            finished_at=now()-interval '2 minutes'""")
        c.exec_driver_sql(
            """INSERT INTO email_classifications(task_id,account_id,uidvalidity,uid,batch_id,status,category,finished_at,attempt_count)
            SELECT task_id,account_id,uidvalidity,44,id,'classified','spam',now()-interval '2 minutes',1 FROM mail_notification_batches WHERE account_id=%s""",
            (shop,),
        )
        c.exec_driver_sql("""UPDATE mail_notification_batches SET pending_uids=NULL,status='delivered',
            attempt_count=1,first_dispatch_at=now()-interval '1 minute'""")
        c.exec_driver_sql("""INSERT INTO execution_attempts(occurrence_id,number,batch_id,dispatch_token,started_at,status,finished_at,provider_reference)
            SELECT originating_occurrence_id,1,id,gen_random_uuid(),first_dispatch_at,'delivered',now(),'100' FROM mail_notification_batches""")
        c.commit()
        command.upgrade(config, HEAD)
        assert c.exec_driver_sql(
            """SELECT count(*),count(*) FILTER(WHERE canonical) FROM email_classifications
            WHERE account_id=%s AND uid=43""",
            (shop,),
        ).one() == (2, 1)
        assert (
            c.exec_driver_sql(
                """SELECT count(*) FROM email_notice_items n JOIN email_message_sources s ON s.id=n.source_id
            WHERE s.account_id=%s AND n.state='delivered'""",
                (shop,),
            ).scalar_one()
            == 1
        )
        # The second folder has an acknowledged send but no proof of the complete membership.
        assert (
            c.exec_driver_sql(
                """SELECT count(*) FROM email_notice_items n JOIN email_message_sources s ON s.id=n.source_id
            WHERE s.account_id<>%s AND n.state='delivered'""",
                (shop,),
            ).scalar_one()
            == 0
        )
        assert (
            c.exec_driver_sql(
                "SELECT count(*) FROM email_notice_items WHERE state='uncertain'"
            ).scalar_one()
            == 1
        )
        assert (
            c.exec_driver_sql(
                "SELECT count(*) FROM email_message_sources WHERE account_id<>%s AND uid=44",
                (shop,),
            ).scalar_one()
            == 0
        )


def test_reset_hold_and_legacy_source_provenance() -> None:
    with isolated_database(BASE) as (_, c, config):
        populate(c)
        c.exec_driver_sql(
            "UPDATE mailbox_sync_state SET observed_uidvalidity=8,reset_uidvalidity=8"
        )
        c.exec_driver_sql(
            "INSERT INTO email_accounts VALUES (gen_random_uuid(),'lost','example.test',993,'lost',true,1)"
        )
        c.commit()
        command.upgrade(config, HEAD)
        assert (
            c.exec_driver_sql(
                "SELECT count(*) FROM mailbox_folder_sync WHERE continuity_reason='missing_cursor' AND uidvalidity IS NULL"
            ).scalar_one()
            == 1
        )
        assert (
            c.exec_driver_sql("""SELECT count(*) FROM mailbox_folder_sync WHERE continuity_state='held'
            AND uidvalidity=7 AND observed_uidvalidity=8 AND reset_uidvalidity=8""").scalar_one()
            == 2
        )
        with pytest.raises(IntegrityError), c.begin_nested():
            c.exec_driver_sql("""INSERT INTO email_classifications(task_id,account_id,uidvalidity,uid,batch_id,status,attempt_count)
                SELECT gen_random_uuid(),account_id,uidvalidity,44,id,'pending',0 FROM mail_notification_batches LIMIT 1""")
        c.exec_driver_sql("""INSERT INTO email_classifications(task_id,account_id,uidvalidity,uid,batch_id,status,attempt_count)
            SELECT task_id,account_id,uidvalidity,44,id,'pending',0 FROM mail_notification_batches LIMIT 1""")
        assert (
            c.exec_driver_sql(
                "SELECT count(*) FROM email_classifications WHERE uid=44 AND source_id IS NOT NULL AND canonical"
            ).scalar_one()
            == 1
        )


@pytest.mark.parametrize("advance", [False, True])
def test_only_unchanged_legacy_cursor_can_be_reversed(advance: bool) -> None:
    with isolated_database(BASE) as (_, c, config):
        populate(c)
        c.exec_driver_sql("DELETE FROM workflow_schedule_bindings")
        c.exec_driver_sql("DELETE FROM email_classifications")
        c.exec_driver_sql("DELETE FROM mail_notification_batches")
        c.exec_driver_sql(
            "UPDATE reminder_delivery_grants SET action='email_read_notify' WHERE email_account_id IS NOT NULL"
        )
        c.commit()
        command.upgrade(config, HEAD)
        if advance:
            c.exec_driver_sql(
                "UPDATE mailbox_folder_sync SET scanned_through=45, revision=revision+1"
            )
            c.commit()
            with pytest.raises(DBAPIError, match="loss"):
                command.downgrade(config, BASE)
            c.rollback()
            assert (
                c.exec_driver_sql(
                    "SELECT min(scanned_through) FROM mailbox_folder_sync"
                ).scalar_one()
                == 45
            )
        else:
            command.downgrade(config, BASE)
            assert (
                c.exec_driver_sql(
                    "SELECT count(*) FROM mailbox_sync_state WHERE scanned_through=44 AND revision=3"
                ).scalar_one()
                == 2
            )


def test_legacy_dispatch_under_later_occurrence_and_recovery_fallback() -> None:
    with isolated_database(BASE) as (_, c, config):
        populate(c)
        c.exec_driver_sql("""INSERT INTO email_classifications(task_id,account_id,uidvalidity,uid,batch_id,status,attempt_count)
            SELECT task_id,account_id,uidvalidity,44,id,'pending',0 FROM mail_notification_batches""")
        c.exec_driver_sql("""UPDATE email_classifications SET status='classified', category=CASE WHEN uid=43 THEN 'important' ELSE 'spam' END,
            finished_at=now()-interval '3 minutes'""")
        c.exec_driver_sql("""UPDATE mail_notification_batches SET pending_uids=NULL,status='delivered',
            attempt_count=1,first_dispatch_at=now()-interval '1 minute'""")
        c.exec_driver_sql("""INSERT INTO email_recovery_episodes(id,task_id,account_id,grant_id,account_generation,
            actor_id,chat_id,bot_id,operation,state,safe_reason,failure_count,retry_count,first_failed_at,last_failed_at,next_retry_at)
            SELECT gen_random_uuid(),g.task_id,a.id,g.id,1,actor_id,chat_id,bot_id,'classification','active','timeout',
                1,0,now()-interval '2 minutes',now()-interval '2 minutes',now()+interval '1 hour'
            FROM reminder_delivery_grants g JOIN email_accounts a ON g.email_account_id=a.id WHERE alias='support'""")
        c.exec_driver_sql("""WITH later AS (
            INSERT INTO scheduled_occurrences(id,task_id,task_type,grant_id,actor_id,due_at,status,ready_at,updated_at)
            SELECT gen_random_uuid(),task_id,task_type,grant_id,actor_id,due_at+interval '5 minutes','delivered',NULL,now()
            FROM scheduled_occurrences RETURNING id,task_id)
            INSERT INTO execution_attempts(occurrence_id,number,batch_id,dispatch_token,started_at,status,finished_at,provider_reference)
            SELECT l.id,1,b.id,gen_random_uuid(),first_dispatch_at,'delivered',now(),'100'
            FROM mail_notification_batches b JOIN later l USING(task_id)""")
        c.commit()
        command.upgrade(config, HEAD)
        assert [
            tuple(row)
            for row in c.exec_driver_sql("""SELECT alias,n.state,n.group_token=a.dispatch_token,n.intent_at=a.started_at
            FROM email_notice_items n JOIN execution_attempts a ON a.batch_id=n.legacy_batch_id
            JOIN email_message_sources s ON s.id=n.source_id JOIN email_accounts m ON m.id=s.account_id
            ORDER BY alias""")
        ] == [
            ("shop", "delivered", True, True),
            ("support", "uncertain", True, True),
        ]


def test_downgrade_excludes_concurrent_writes_and_checks_period_end() -> None:
    with isolated_database(BASE) as (url, c, config):
        populate(c)
        c.exec_driver_sql("DELETE FROM workflow_schedule_bindings")
        c.exec_driver_sql("DELETE FROM email_classifications")
        c.exec_driver_sql("DELETE FROM mail_notification_batches")
        c.exec_driver_sql(
            "UPDATE reminder_delivery_grants SET action='email_read_notify' WHERE email_account_id IS NOT NULL"
        )
        c.commit()
        command.upgrade(config, HEAD)
        with session(url) as writer:
            end = writer.exec_driver_sql("""UPDATE email_coverage_intervals SET period_end=period_end+interval '1 second'
                RETURNING period_end""").first()
            with pytest.raises(DBAPIError) as busy:
                command.downgrade(config, BASE)
            assert getattr(busy.value.orig, "sqlstate", None) == "55P03"
            c.rollback()
        with pytest.raises(DBAPIError, match="loss"):
            command.downgrade(config, BASE)
        c.rollback()
        assert (
            c.exec_driver_sql(
                "SELECT distinct period_end FROM email_coverage_intervals"
            ).one()
            == end
        )
        assert (
            c.exec_driver_sql("SELECT version_num FROM alembic_version").scalar_one()
            == HEAD
        )


def test_sparse_scan_count_cannot_prove_erased_uid_membership() -> None:
    with isolated_database(BASE) as (_, c, config):
        populate(c)
        # 0016 permits a scan with gaps. After settlement its original [43,44]
        # cannot be distinguished from [43,45] by the count and window alone.
        c.exec_driver_sql("UPDATE mailbox_sync_state SET scanned_through=45")
        c.exec_driver_sql("UPDATE mail_notification_batches SET scan_through=45")
        c.exec_driver_sql("""UPDATE email_classifications SET status='classified',category='spam',
            finished_at=now()-interval '2 minutes'""")
        c.exec_driver_sql("""INSERT INTO email_classifications(task_id,account_id,uidvalidity,uid,batch_id,status,category,finished_at,attempt_count)
            SELECT task_id,account_id,uidvalidity,45,id,'classified','important',now()-interval '2 minutes',1 FROM mail_notification_batches""")
        assert c.exec_driver_sql(
            "SELECT bool_and(pending_uids=ARRAY[43,44]::bigint[]) FROM mail_notification_batches"
        ).scalar_one()
        c.exec_driver_sql("""UPDATE mail_notification_batches SET pending_uids=NULL,status='delivered',
            attempt_count=1,first_dispatch_at=now()-interval '1 minute'""")
        c.exec_driver_sql("""INSERT INTO execution_attempts(occurrence_id,number,batch_id,dispatch_token,started_at,status,finished_at,provider_reference)
            SELECT originating_occurrence_id,1,id,gen_random_uuid(),first_dispatch_at,'delivered',now(),'100' FROM mail_notification_batches""")
        c.commit()
        command.upgrade(config, HEAD)
        assert (
            c.exec_driver_sql("""SELECT count(*),bool_and(state='uncertain' AND email_notice_items.reason='legacy_hold'
            AND group_token=dispatch_token AND ready_at IS NULL)
            FROM email_notice_items JOIN execution_attempts ON batch_id=legacy_batch_id""").one()
            == (2, True)
        )
