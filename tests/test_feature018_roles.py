from uuid import uuid4

import pytest
from sqlalchemy import Connection
from sqlalchemy.exc import IntegrityError, ProgrammingError

from alembic import command
from tests.fixtures.credential_store import restricted_roles
from tests.fixtures.email_monitoring import isolated_database
from tests.fixtures.feature018 import BASE, populate, session

pytestmark = pytest.mark.postgres


def test_runtime_grants_and_evidence_fences() -> None:
    with isolated_database(BASE) as (url, c, config):
        actor = populate(c)
        c.exec_driver_sql("""UPDATE email_classifications SET status='classified',category='important',
            finished_at=now(),prompt_version_id=(SELECT min(id) FROM email_prompt_versions)""")
        c.commit()
        command.upgrade(config, "head")
        account = c.exec_driver_sql(
            "SELECT id FROM email_accounts LIMIT 1"
        ).scalar_one()
        grant = uuid4()
        with restricted_roles(c) as roles:
            for role in ("bot", "worker"):
                with session(url, roles[role]) as db:
                    for statement in (
                        "INSERT INTO workflow_definition_revisions DEFAULT VALUES",
                        "UPDATE ai_allowance_policies SET daily_limit=99",
                        "UPDATE email_case_events SET revision=1",
                        "UPDATE workflow_schedule_approvals SET approved_targets='{}'",
                        "UPDATE workflow_runs SET approved_targets='{}'",
                        "UPDATE ai_allowance_policy_changes SET daily_limit=0",
                        "UPDATE credential_records SET revision=99",
                        "UPDATE email_processing_items SET ordinal=2",
                    ):
                        with pytest.raises(ProgrammingError), db.begin_nested():
                            db.exec_driver_sql(statement)
            with session(url, roles["bot"]) as bot:
                assert not bot.exec_driver_sql(
                    """SELECT retire_paused_binding(task_id,grant_id,%s,%s,7)
                      FROM workflow_schedule_bindings""",
                    (actor, actor),
                ).scalar_one()
                for query in (
                    "DELETE FROM workflow_schedule_bindings",
                    "UPDATE result_notifications SET source_id=gen_random_uuid()",
                    "SELECT output FROM workflow_step_runs",
                    "SELECT ciphertext FROM credential_records",
                    "SELECT summary FROM email_classifications",
                    "UPDATE email_ai_attempts SET state='released'",
                ):
                    with pytest.raises(ProgrammingError), bot.begin_nested():
                        bot.exec_driver_sql(query)
                bot.exec_driver_sql(
                    """INSERT INTO email_mailbox_grants(id,actor_id,chat_id,bot_id,account_id,account_generation,folder,action,activated_at)
                    VALUES (%s,%s,%s,7,%s,1,'INBOX','read',now())""",
                    (grant, actor, actor, account),
                )
                bot.exec_driver_sql(
                    "UPDATE mailbox_folder_sync SET reset_uidvalidity=observed_uidvalidity WHERE account_id=%s",
                    (account,),
                )
                bot.exec_driver_sql("SELECT processing_counts FROM workflow_step_runs")
            with session(url, roles["worker"]) as worker:
                assert not worker.exec_driver_sql(
                    "SELECT lock_allowance_policy(%s,%s,7,'classification')",
                    (actor, actor),
                ).scalar_one()
                assert worker.exec_driver_sql(
                    "SELECT lock_mailbox_grant(%s,%s,%s,7,%s,1,'read')",
                    (grant, actor, actor, account),
                ).scalar_one()
                assert not worker.exec_driver_sql(
                    "SELECT lock_mailbox_grant(%s,%s,%s,7,%s,1,'read')",
                    (grant, actor + 1, actor, account),
                ).scalar_one()
                worker.exec_driver_sql(
                    "UPDATE workflow_step_runs SET processing_counts='{}'"
                )
                assert (
                    worker.exec_driver_sql(
                        "UPDATE email_notice_items SET state='suppressed' RETURNING source_id"
                    ).rowcount
                    == 2
                )
                day = uuid4()
                worker.exec_driver_sql(
                    """INSERT INTO ai_allowance_days(id,actor_id,chat_id,bot_id,purpose,utc_date)
                    VALUES (%s,%s,%s,7,'classification',current_date)""",
                    (day, actor, actor),
                )
                attempt = uuid4()
                assert (
                    worker.exec_driver_sql(
                        """INSERT INTO email_ai_attempts(dispatch_id,purpose,classification_id,
                    attempt_number,day_id,source_id,prompt_version_id,claim_token,reserved_at,intent_at,state)
                    SELECT %s,'classification',result_id,1,%s,source_id,prompt_version_id,gen_random_uuid(),
                    now(),now(),'permitted' FROM email_classifications WHERE account_id=%s""",
                        (attempt, day, account),
                    ).rowcount
                    == 1
                )
                with pytest.raises(IntegrityError), worker.begin_nested():
                    worker.exec_driver_sql(
                        "UPDATE email_ai_attempts SET state='observed' WHERE dispatch_id=%s",
                        (attempt,),
                    )
                assert (
                    worker.exec_driver_sql(
                        """UPDATE email_ai_attempts SET state='observed',settled_at=clock_timestamp(),
                    input_tokens=12,output_tokens=0 WHERE dispatch_id=%s AND state='permitted'""",
                        (attempt,),
                    ).rowcount
                    == 1
                )
                assert (
                    worker.exec_driver_sql(
                        "SELECT total_tokens FROM email_ai_attempts WHERE dispatch_id=%s",
                        (attempt,),
                    ).scalar_one()
                    is None
                )
                with pytest.raises(ProgrammingError), worker.begin_nested():
                    worker.exec_driver_sql(
                        "UPDATE email_ai_attempts SET day_id=gen_random_uuid()"
                    )
                notice = """INSERT INTO result_notifications(id,source_kind,source_id,actor_id,chat_id,bot_id,locale,state,created_at)
                    VALUES(gen_random_uuid(),'ai_exhausted',%s,%s,%s,7,'en','pending',now())"""
                denied(
                    worker,
                    "UPDATE ai_allowance_days SET first_exhausted_at=now(),exhausted_limit=1 WHERE id=%s",
                    (day,),
                )
                denied(
                    worker,
                    """INSERT INTO ai_allowance_days(id,actor_id,chat_id,bot_id,purpose,utc_date,first_exhausted_at,exhausted_limit)
                    VALUES (gen_random_uuid(),%s,%s,7,'classification',current_date+1,now(),0)""",
                    (actor, actor),
                )
                denied(worker, notice, (day, actor, actor))
            with session(url) as owner:
                assert owner.exec_driver_sql(
                    "SELECT first_exhausted_at,exhausted_limit FROM ai_allowance_days"
                ).one() == (None, None)
                assert (
                    owner.exec_driver_sql(
                        "SELECT count(*) FROM result_notifications"
                    ).scalar_one()
                    == 0
                )
                with pytest.raises(IntegrityError), owner.begin_nested():
                    owner.exec_driver_sql(notice, (day, actor, actor))
                # An owner-seeded zero-limit day has no submissions. Runtime
                # publication from a marker alone must still be rejected.
                day = uuid4()
                owner.exec_driver_sql(
                    """INSERT INTO ai_allowance_days(id,actor_id,chat_id,bot_id,purpose,utc_date,first_exhausted_at,exhausted_limit)
                    VALUES (%s,%s,%s,7,'automated_drafting',current_date,now(),0)""",
                    (day, actor, actor),
                )
            for role in ("bot", "worker"):
                with session(url, roles[role]) as db:
                    denied(db, notice, (day, actor, actor))
            with session(url) as owner:
                owner.exec_driver_sql(notice, (day, actor, actor))
                with pytest.raises(IntegrityError) as duplicate, owner.begin_nested():
                    owner.exec_driver_sql(notice, (day, actor, actor))
                assert getattr(duplicate.value.orig, "sqlstate", None) == "23505"
                with pytest.raises(IntegrityError), owner.begin_nested():
                    owner.exec_driver_sql(
                        "UPDATE ai_allowance_days SET exhausted_limit=2"
                    )
            with session(url, roles["bot"]) as bot:
                assert (
                    bot.exec_driver_sql(
                        "SELECT source_id FROM result_notifications WHERE source_kind='ai_exhausted' FOR UPDATE"
                    ).scalar_one()
                    == day
                )
                bot.exec_driver_sql(
                    "UPDATE email_mailbox_grants SET revoked_at=clock_timestamp() WHERE id=%s",
                    (grant,),
                )
                with pytest.raises(IntegrityError), bot.begin_nested():
                    bot.exec_driver_sql(
                        "UPDATE email_mailbox_grants SET revoked_at=NULL"
                    )
            with session(url, roles["worker"]) as worker:
                assert not worker.exec_driver_sql(
                    "SELECT lock_mailbox_grant(%s,%s,%s,7,%s,1,'read')",
                    (grant, actor, actor, account),
                ).scalar_one()
                with pytest.raises(ProgrammingError), worker.begin_nested():
                    worker.exec_driver_sql(
                        "UPDATE email_mailbox_grants SET revoked_at=NULL"
                    )
            with session(url, roles["credential_operator"]) as operator:
                with pytest.raises(ProgrammingError), operator.begin_nested():
                    operator.exec_driver_sql(
                        "SELECT lock_mailbox_grant(%s,%s,%s,7,%s,1,'read')",
                        (grant, actor, actor, account),
                    )


def denied(db: Connection, sql: str, args: tuple[object, ...] = ()) -> None:
    with pytest.raises(ProgrammingError) as error, db.begin_nested():
        db.exec_driver_sql(sql, args)
    assert getattr(error.value.orig, "sqlstate", None) == "42501"


def test_bot_cannot_substitute_an_unapproved_revision() -> None:
    with isolated_database(BASE) as (url, c, config):
        populate(c)
        command.upgrade(config, "head")
        original = c.exec_driver_sql(
            "SELECT revision_id FROM workflow_schedule_bindings"
        ).scalar_one()
        other = c.exec_driver_sql("""INSERT INTO workflow_definition_revisions(id,definition_id,revision,format_version,definition,digest,imported_at)
            SELECT gen_random_uuid(),definition_id,2,1,definition,repeat('a',64),now() FROM workflow_definition_revisions RETURNING id""").scalar_one()
        with restricted_roles(c) as roles, session(url, roles["bot"]) as bot:
            with pytest.raises(IntegrityError) as error, bot.begin_nested():
                bot.exec_driver_sql(
                    "UPDATE workflow_schedule_bindings SET revision_id=%s", (other,)
                )
            assert getattr(error.value.orig, "sqlstate", None) == "23503"
            assert (
                bot.exec_driver_sql(
                    "SELECT revision_id FROM workflow_schedule_bindings"
                ).scalar_one()
                == original
            )
            assert (
                bot.exec_driver_sql(
                    "UPDATE workflow_schedule_bindings SET grant_id=NULL,approved_actions='[]'"
                ).rowcount
                == 1
            )


def test_worker_classification_can_settle_but_not_rewrite_identity() -> None:
    with isolated_database(BASE) as (url, c, config):
        populate(c)
        command.upgrade(config, "head")
        with restricted_roles(c) as roles, session(url, roles["worker"]) as worker:
            query = "SELECT result_id,source_id,account_id,task_id,uidvalidity,uid,batch_id,processing_batch_id,canonical FROM email_classifications ORDER BY result_id"
            before = worker.exec_driver_sql(query).all()
            assert len(before) == 2
            for field in before[0]._mapping:
                denied(
                    worker,
                    f"UPDATE email_classifications SET {field}={field} WHERE result_id=%s",
                    (before[0].result_id,),
                )
            with pytest.raises(IntegrityError) as noncanonical, worker.begin_nested():
                worker.exec_driver_sql("""INSERT INTO email_classifications(task_id,account_id,uidvalidity,uid,batch_id,status,attempt_count,canonical)
                    SELECT task_id,account_id,uidvalidity,44,id,'pending',0,false FROM mail_notification_batches LIMIT 1""")
            assert getattr(noncanonical.value.orig, "sqlstate", None) == "23514"
            assert worker.exec_driver_sql(query).all() == before
            assert worker.exec_driver_sql(
                """UPDATE email_classifications SET status='classified',category='spam',finished_at=now()
                WHERE result_id=%s RETURNING canonical""",
                (before[0].result_id,),
            ).scalar_one()


def test_worker_cannot_invent_classification_membership() -> None:
    with isolated_database(BASE) as (url, c, config):
        populate(c)
        command.upgrade(config, "head")
        c.exec_driver_sql("""UPDATE mail_notification_batches SET classification_grant_id=NULL
            WHERE account_id=(SELECT id FROM email_accounts WHERE alias='support')""")
        c.exec_driver_sql("""UPDATE mail_notification_batches SET pending_uids=NULL,status='delivered',attempt_count=1,
            first_dispatch_at=now() WHERE classification_grant_id IS NOT NULL""")
        with restricted_roles(c) as roles, session(url, roles["worker"]) as worker:
            batches = (
                worker.exec_driver_sql("SELECT id FROM mail_notification_batches")
                .scalars()
                .all()
            )
            assert len(batches) == 2
            for batch in batches:
                with pytest.raises(IntegrityError) as invalid, worker.begin_nested():
                    worker.exec_driver_sql(
                        """INSERT INTO email_classifications(task_id,account_id,uidvalidity,uid,batch_id,status,attempt_count)
                        SELECT task_id,account_id,uidvalidity,44,id,'pending',0 FROM mail_notification_batches WHERE id=%s""",
                        (batch,),
                    )
                assert getattr(invalid.value.orig, "sqlstate", None) == "23514"
            assert (
                worker.exec_driver_sql(
                    "SELECT count(*) FROM email_classifications WHERE uid=44"
                ).scalar_one()
                == 0
            )


def test_only_bot_admits_interactive_reply() -> None:
    with isolated_database(BASE) as (url, c, config):
        populate(c)
        command.upgrade(config, "head")
        query = """INSERT INTO email_reply_operations
            (id,actor_id,chat_id,bot_id,account_id,account_generation,mailbox,task_id,monitor_grant_id,receipt_key,kind,state,created_at,eligible_until)
            SELECT gen_random_uuid(),actor_id,chat_id,bot_id,email_account_id,1,'INBOX',task_id,id,'discover','discover','queued',now(),now()+interval '1 hour'
            FROM reminder_delivery_grants WHERE email_account_id IS NOT NULL LIMIT 1"""
        with restricted_roles(c) as roles:
            with session(url, roles["worker"]) as worker:
                denied(worker, query)
                assert (
                    worker.exec_driver_sql(
                        "SELECT count(*) FROM email_reply_operations"
                    ).scalar_one()
                    == 0
                )
            with session(url, roles["bot"]) as bot:
                assert bot.exec_driver_sql(query).rowcount == 1


@pytest.mark.parametrize("scheduled", [False, True])
def test_worker_draft_requires_authorized_batch_origin(scheduled: bool) -> None:
    with isolated_database(BASE) as (url, c, config):
        populate(c)
        command.upgrade(config, "head")
        account = c.exec_driver_sql(
            "SELECT id FROM email_accounts WHERE alias='shop'"
        ).scalar_one()
        read, ai, batch = uuid4(), uuid4(), uuid4()
        c.exec_driver_sql(
            """INSERT INTO email_mailbox_grants(id,actor_id,chat_id,bot_id,account_id,account_generation,folder,action,activated_at)
            SELECT %s,actor_id,chat_id,bot_id,%s,1,'INBOX','read',now() FROM workflow_runs""",
            (read, account),
        )
        c.exec_driver_sql(
            """INSERT INTO email_reply_ai_grants(id,actor_id,chat_id,bot_id,account_id,account_generation,mailbox,activated_at)
            SELECT %s,actor_id,chat_id,bot_id,%s,1,'INBOX',now() FROM workflow_runs""",
            (ai, account),
        )
        c.exec_driver_sql(
            """INSERT INTO email_processing_batches(id,run_id,producing_step,account_id,folder,actor_id,chat_id,bot_id,grant_generation,purpose,stage,selected_at,selection_limit)
            SELECT %s,id,1,%s,'INBOX',actor_id,chat_id,bot_id,%s,'drafting','candidates',now(),10 FROM workflow_runs""",
            (batch, account, read),
        )
        c.exec_driver_sql(
            """INSERT INTO email_processing_items(batch_id,source_id,ordinal,disposition,purpose,threshold_key,stage_evidence)
            SELECT %s,id,uid-42,'pending','drafting',0,'{}' FROM email_message_sources WHERE account_id=%s""",
            (batch, account),
        )
        draft = """INSERT INTO email_reply_operations(id,actor_id,chat_id,bot_id,account_id,account_generation,mailbox,mailbox_grant_id,
            batch_id,source_id,uidvalidity,uid,reply_ai_grant_id,kind,state,created_at,eligible_until)
            SELECT gen_random_uuid(),b.actor_id,b.chat_id,b.bot_id,b.account_id,1,b.folder,b.grant_generation,
                b.id,s.id,s.uidvalidity,s.uid,%s,'draft','queued',now(),now()+interval '1 hour'
            FROM email_processing_batches b JOIN email_processing_items i ON i.batch_id=b.id
            JOIN email_message_sources s ON s.id=i.source_id WHERE s.uid=%s"""
        with restricted_roles(c) as roles:
            with session(url, roles["worker"]) as worker:
                with pytest.raises(IntegrityError) as invalid, worker.begin_nested():
                    worker.exec_driver_sql(draft, (ai, 43))
                assert getattr(invalid.value.orig, "sqlstate", None) == "23514"
            c.exec_driver_sql(
                """UPDATE workflow_runs SET approved_targets=jsonb_build_object('drafting',
                jsonb_build_array(jsonb_build_object('read',%s::uuid,'reply_ai',%s::uuid)))""",
                (read, ai),
            )
            if scheduled:
                c.exec_driver_sql("""WITH occurrence AS (
                    INSERT INTO scheduled_occurrences(id,task_id,task_type,grant_id,actor_id,due_at,status,ready_at,updated_at)
                    SELECT gen_random_uuid(),task_id,'workflow',generation_id,actor_id,now(),'ready',now(),now()
                    FROM workflow_schedule_approvals RETURNING id,task_id,grant_id)
                    UPDATE workflow_runs SET trigger_kind='scheduled',manual_delivery_key=NULL,
                        schedule_task_id=o.task_id,grant_id=o.grant_id,occurrence_id=o.id FROM occurrence o""")
                c.commit()
                with session(url, roles["worker"]) as worker:
                    with (
                        pytest.raises(IntegrityError) as missing_consent,
                        worker.begin_nested(),
                    ):
                        worker.exec_driver_sql(draft, (ai, 43))
                    assert (
                        getattr(missing_consent.value.orig, "sqlstate", None) == "23514"
                    )
                c.exec_driver_sql("""UPDATE workflow_schedule_approvals SET approved_targets=(SELECT approved_targets FROM workflow_runs),
                    approved_purposes='["drafting"]',legacy_backfill=false,delivery_key='discover' """)
            c.commit()
            with session(url, roles["worker"]) as worker:
                assert worker.exec_driver_sql(draft, (ai, 43)).rowcount == 1
                with (
                    pytest.raises(IntegrityError) as wrong_purpose,
                    worker.begin_nested(),
                ):
                    worker.exec_driver_sql(
                        """INSERT INTO email_classifications(account_id,uidvalidity,uid,processing_batch_id,source_id,status,attempt_count)
                        SELECT account_id,uidvalidity,uid,%s,id,'pending',0 FROM email_message_sources WHERE account_id=%s AND uid=44""",
                        (batch, account),
                    )
                assert getattr(wrong_purpose.value.orig, "sqlstate", None) == "23514"
            c.exec_driver_sql("UPDATE email_reply_ai_grants SET revoked_at=now()")
            c.commit()
            with session(url, roles["worker"]) as worker:
                with pytest.raises(IntegrityError) as revoked, worker.begin_nested():
                    worker.exec_driver_sql(draft, (ai, 44))
                assert getattr(revoked.value.orig, "sqlstate", None) == "23514"
                assert (
                    worker.exec_driver_sql(
                        "SELECT uid FROM email_reply_operations"
                    ).scalar_one()
                    == 43
                )


def test_worker_must_use_initial_case_defaults() -> None:
    with isolated_database(BASE) as (url, c, config):
        populate(c)
        command.upgrade(config, "head")
        account = c.exec_driver_sql(
            "SELECT id FROM email_accounts WHERE alias='shop'"
        ).scalar_one()
        insert = """INSERT INTO email_message_sources(id,account_id,folder,uidvalidity,uid,
            discovered_at,disposition{column}) VALUES(gen_random_uuid(),%s,'INBOX',7,45,now(),'discovered'{value})"""
        with restricted_roles(c) as roles:
            with session(url, roles["worker"]) as worker:
                for column, value in (
                    ("case_state,case_revision", "'resolved',0"),
                    ("case_state,case_revision", "'open',3"),
                    ("case_state", "'resolved'"),
                    ("case_revision", "3"),
                ):
                    denied(
                        worker,
                        insert.format(column="," + column, value="," + value),
                        (account,),
                    )
                assert (
                    worker.exec_driver_sql(
                        "SELECT count(*) FROM email_message_sources WHERE uid=45"
                    ).scalar_one()
                    == 0
                )
                worker.exec_driver_sql(insert.format(column="", value=""), (account,))
                denied(
                    worker,
                    "UPDATE email_message_sources SET case_state='resolved',case_revision=1 WHERE uid=45",
                )
            assert c.exec_driver_sql(
                "SELECT case_state,case_revision FROM email_message_sources WHERE uid=45"
            ).one() == ("open", 0)
