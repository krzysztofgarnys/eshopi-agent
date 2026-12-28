"""Shared recovery scope and notice source definitions."""

from eshopi_agent.persistence.email.account_models import LockedEmailAccount
from eshopi_agent.persistence.email.monitoring_models import RecoveryEpisodeRow
from eshopi_agent.persistence.tasks.models import (
    GrantRow,
    TaskRow,
)
from eshopi_agent.shared.tasks import (
    CLASSIFY_AND_NOTIFY,
    EMAIL_MONITOR,
    READ_AND_NOTIFY,
    State,
)

IMAP = "imap"
CLASSIFICATION = "classification"
ONGOING = "recovery_ongoing"
SUCCESS = "recovery_success"


def matches(
    episode: RecoveryEpisodeRow,
    task: TaskRow,
    grant: GrantRow,
    account: LockedEmailAccount,
) -> bool:
    return (
        task.task_type == EMAIL_MONITOR
        and task.state == State.ENABLED
        and task.id == episode.task_id == grant.task_id
        and task.owner_id == grant.actor_id == episode.actor_id
        and grant.bot_id == episode.bot_id
        and grant.chat_id == episode.chat_id
        and grant.id == episode.grant_id
        and grant.held_at is None
        and task.email_account_id
        == grant.email_account_id
        == account.id
        == episode.account_id
        and account.enabled
        and grant.account_generation
        == account.authorization_generation
        == episode.account_generation
        and (
            grant.action == CLASSIFY_AND_NOTIFY
            or (episode.operation == IMAP and grant.action == READ_AND_NOTIFY)
        )
    )
