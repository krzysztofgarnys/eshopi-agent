from uuid import uuid4

import pytest
from sqlalchemy.exc import IntegrityError, ProgrammingError

from alembic import command
from tests.fixtures.credential_store import restricted_roles
from tests.fixtures.email_monitoring import isolated_database

pytestmark = pytest.mark.postgres


@pytest.mark.parametrize("upgrade", [False, True])
def test_workflow_schema_and_role_boundaries(upgrade: bool) -> None:
    with isolated_database("0015_semantic_gap_categories" if upgrade else "head") as (
        _,
        connection,
        config,
    ):
        if upgrade:
            connection.exec_driver_sql(
                "INSERT INTO tasks (id, owner_id, task_type, name, reminder_text, "
                "frequency, interval_minutes, state) "
                "VALUES (%s, 4, 'reminder', 'Existing', 'Text', 'interval', 10, 'paused')",
                (uuid4(),),
            )
            connection.exec_driver_sql(
                "INSERT INTO capability_gap_categories (actor_id,chat_id,bot_id,capability_id) "
                "VALUES (4,4,7,'orders.import.allegro')"
            )
            connection.exec_driver_sql(
                "INSERT INTO capability_gap_observations "
                "(actor_id,chat_id,bot_id,request_digest,capability_id,capability_description,recorded_at,candidate_id) "
                "VALUES (4,4,7,repeat('0',64),'orders.import.allegro','Import orders',now(),'orders.import.allegro')"
            )
            connection.commit()
            command.upgrade(config, "head")
            assert (
                connection.exec_driver_sql(
                    "SELECT candidate_id FROM capability_gap_observations"
                ).scalar_one()
                == "orders.import.allegro"
            )
            assert (
                connection.exec_driver_sql("SELECT name FROM tasks").scalar_one()
                == "Existing"
            )
            assert (
                connection.exec_driver_sql(
                    "SELECT capability_id FROM capability_gap_categories"
                ).scalar_one()
                == "orders.import.allegro"
            )
        command.check(config)
        connection.commit()
        definitions = "workflow_definition_revisions"
        with restricted_roles(connection) as roles:
            for role, name in roles.items():
                with connection.begin():
                    connection.exec_driver_sql(f"SET LOCAL ROLE {name}")
                    if role in {"bot", "worker"}:
                        connection.exec_driver_sql(
                            f"SELECT revision FROM {definitions}"
                        )
                    else:
                        with pytest.raises(ProgrammingError), connection.begin_nested():
                            connection.exec_driver_sql(
                                f"SELECT revision FROM {definitions}"
                            )
                    with pytest.raises(ProgrammingError), connection.begin_nested():
                        connection.exec_driver_sql(f"DELETE FROM {definitions}")
                    with pytest.raises(ProgrammingError), connection.begin_nested():
                        connection.exec_driver_sql(
                            f"INSERT INTO {definitions} DEFAULT VALUES"
                        )
                    if role == "bot":
                        with pytest.raises(ProgrammingError), connection.begin_nested():
                            connection.exec_driver_sql(
                                "SELECT output FROM workflow_step_runs"
                            )
                        with pytest.raises(ProgrammingError), connection.begin_nested():
                            connection.exec_driver_sql(
                                "INSERT INTO workflow_runs (occurrence_id) VALUES (NULL)"
                            )
                    if role == "worker":
                        with pytest.raises(ProgrammingError), connection.begin_nested():
                            connection.exec_driver_sql(
                                "INSERT INTO workflow_runs (manual_delivery_key) VALUES (NULL)"
                            )
                    if role in {"bot", "account_lock"}:
                        with pytest.raises(ProgrammingError), connection.begin_nested():
                            connection.exec_driver_sql(
                                "SELECT ciphertext FROM credential_records"
                            )


def test_workflow_lifecycle_and_scope_constraints() -> None:
    with isolated_database() as (_, connection, _):
        definition, revision, run = uuid4(), uuid4(), uuid4()
        connection.exec_driver_sql(
            "INSERT INTO workflow_definitions (id,actor_id,chat_id,bot_id,slug,created_at) "
            "VALUES (%s,4,4,7,'workflow',now())",
            (definition,),
        )
        connection.exec_driver_sql(
            "INSERT INTO workflow_definition_revisions "
            "(id,definition_id,revision,format_version,definition,digest,imported_at) "
            "VALUES (%s,%s,1,1,'{\"steps\":[{}]}',repeat('0',64),now())",
            (revision, definition),
        )
        connection.exec_driver_sql(
            "INSERT INTO mutation_receipts (delivery_key) VALUES ('telegram:7:4:1')"
        )
        admission = (
            "INSERT INTO workflow_runs (id,definition_id,revision_id,actor_id,chat_id,bot_id,"
            "trigger_kind,manual_delivery_key,approved_actions,status,created_at,updated_at) "
            "VALUES (%s,%s,%s,4,%s,7,%s,'telegram:7:4:1','[]','queued',now(),now())"
        )
        for chat, trigger in ((5, "manual"), (4, "scheduled")):
            with pytest.raises(IntegrityError), connection.begin_nested():
                connection.exec_driver_sql(
                    admission, (run, definition, revision, chat, trigger)
                )
        connection.exec_driver_sql(admission, (run, definition, revision, 4, "manual"))
        connection.exec_driver_sql(
            "INSERT INTO workflow_step_runs "
            "(run_id,position,step_id,skill_id,contract_version,status,attempt_count,created_at,updated_at) "
            "VALUES (%s,1,'step','telegram.notify',1,'pending',0,now(),now())",
            (run,),
        )
        for invalid in (
            "UPDATE workflow_runs SET status='failed',finished_at=now()",
            "UPDATE workflow_runs SET updated_at=created_at - interval '1 second'",
            "UPDATE workflow_step_runs SET status='ready'",
            "UPDATE workflow_step_runs SET status='claimed',claim_token=gen_random_uuid()",
            "UPDATE workflow_step_runs SET status='reconciling',claim_token=gen_random_uuid(),"
            "claim_until=now(),started_at=now()",
            "UPDATE workflow_step_runs SET status='succeeded',finished_at=now()",
            "UPDATE workflow_step_runs SET position=33",
        ):
            with pytest.raises(IntegrityError), connection.begin_nested():
                connection.exec_driver_sql(invalid)

        connection.exec_driver_sql(
            "UPDATE workflow_step_runs SET status='reconciling',claim_token=gen_random_uuid(),"
            "claim_until=now(),reconcile_until=now()+ interval '1 second',started_at=now()"
        )
        for outcome, intent in (("uncertain", "NULL"), ("abandoned", "now()")):
            with pytest.raises(IntegrityError), connection.begin_nested():
                connection.exec_driver_sql(
                    "INSERT INTO workflow_step_attempts "
                    "(run_id,position,number,claim_token,started_at,intent_at,finished_at,outcome) "
                    f"VALUES (%s,1,1,gen_random_uuid(),now(),{intent},now(),%s)",
                    (run, outcome),
                )
