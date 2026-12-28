import subprocess
import sys

import pytest
from sqlalchemy import text

from alembic import command
from eshopi_agent.integrations.openai_classification import (
    INSTRUCTIONS as CLASSIFICATION,
)
from eshopi_agent.integrations.openai_reply import INSTRUCTIONS as REPLY
from tests.fixtures.credential_store import restricted_roles
from tests.fixtures.email_monitoring import isolated_database


def test_bot_can_resolve_the_prompt_foreign_key_in_isolation() -> None:
    subprocess.run(
        [
            sys.executable,
            "-I",
            "-c",
            "from eshopi_agent.persistence.email.reply_models import ReplyOperationRow; "
            "key = next(iter(ReplyOperationRow.__table__.c.prompt_version_id.foreign_keys)); "
            "assert str(key.column) == 'email_prompt_versions.id'",
        ],
        capture_output=True,
        check=True,
    )


@pytest.mark.postgres
@pytest.mark.parametrize("start", ["head", "0011_execution_feedback"])
def test_prompt_baselines_migration_and_permissions(start: str) -> None:
    with isolated_database(start) as (_, connection, config):
        if start != "head":
            connection.execute(
                text("INSERT INTO mutation_receipts VALUES ('legacy-fixture')")
            )
            connection.execute(
                text("""
                INSERT INTO email_reply_operations
                    (id, actor_id, chat_id, bot_id, account_id, account_generation, mailbox,
                     task_id, monitor_grant_id, receipt_key, kind, state, created_at, eligible_until)
                VALUES (gen_random_uuid(), 1, 1, 1, gen_random_uuid(), 1, 'INBOX',
                        gen_random_uuid(), gen_random_uuid(), 'legacy-fixture',
                        'discover', 'completed', now(), now())
            """)
            )
            connection.commit()
            command.upgrade(config, "head")
            prior = connection.execute(
                text("""
                SELECT state, prompt_version_id FROM email_reply_operations
                WHERE receipt_key = 'legacy-fixture'
            """)
            ).one()
            assert tuple(prior) == ("completed", None)
        versions = connection.execute(
            text(
                "SELECT capability, version, instructions FROM email_prompt_versions "
                "JOIN email_prompt_active USING (capability) "
                "WHERE id = version_id ORDER BY capability"
            )
        ).all()
        assert [tuple(row) for row in versions] == [
            ("classification", "baseline-v1", CLASSIFICATION),
            ("reply", "baseline-v1", REPLY),
        ]
        with restricted_roles(connection) as roles:
            for kind, role in roles.items():
                privileges = connection.execute(
                    text("""
                        SELECT has_table_privilege(:role, 'email_prompt_active', 'SELECT'),
                               has_table_privilege(:role, 'email_prompt_versions', 'INSERT,UPDATE'),
                               has_table_privilege(:role, 'email_prompt_activations', 'SELECT,INSERT'),
                               has_table_privilege(:role, 'email_prompt_evaluation_runs', 'SELECT,INSERT'),
                               has_column_privilege(:role, 'email_reply_operations',
                                                    'prompt_version_id', 'UPDATE')
                    """),
                    {"role": role},
                ).one()
                assert tuple(privileges) == (
                    kind == "worker",
                    False,
                    False,
                    False,
                    kind == "worker",
                )
            assert (
                connection.execute(
                    text(
                        "SELECT has_table_privilege('public', 'email_prompt_active', 'SELECT')"
                    )
                ).scalar_one()
                is False
            )
