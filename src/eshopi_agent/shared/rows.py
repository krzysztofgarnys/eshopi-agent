"""Shared PostgreSQL schema for task definitions and execution history."""

from dataclasses import dataclass
from datetime import datetime, time
from uuid import UUID, uuid4

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    Integer,
    LargeBinary,
    SmallInteger,
    String,
    Text,
    Time,
    UniqueConstraint,
    Uuid,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from eshopi_agent.shared.scheduling import LocalGap
from eshopi_agent.shared.tasks import (
    Definition,
    DeliveryState,
    EmailTarget,
    Frequency,
    Schedule,
    State,
    Task,
)


class Base(DeclarativeBase):
    pass


class EmailAccountRow(Base):
    __tablename__ = "email_accounts"
    __table_args__ = (
        UniqueConstraint("host", "port", "login", name="uq_email_account_address"),
        CheckConstraint(
            "port BETWEEN 1 AND 65535 AND authorization_generation > 0",
            name="ck_email_account_identity",
        ),
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    alias: Mapped[str] = mapped_column(String(32), unique=True)
    host: Mapped[str] = mapped_column(String(253))
    port: Mapped[int] = mapped_column(Integer)
    login: Mapped[str] = mapped_column(String(254))
    enabled: Mapped[bool]
    authorization_generation: Mapped[int] = mapped_column(BigInteger)

    def target(self, reset: int | None = None) -> EmailTarget:
        return EmailTarget(self.id, self.alias, self.authorization_generation, reset)


@dataclass(frozen=True)
class LockedEmailAccount:
    id: UUID
    alias: str
    enabled: bool
    authorization_generation: int


async def lock_email_account(
    session: AsyncSession, account_id: UUID
) -> LockedEmailAccount | None:
    result = await session.execute(
        text(
            "SELECT alias, enabled, authorization_generation FROM lock_email_account(:id)"
        ),
        {"id": account_id},
    )
    row = result.one_or_none()
    if row is None:
        return None
    return LockedEmailAccount(
        account_id, str(row.alias), bool(row.enabled), int(row.authorization_generation)
    )


class CredentialRow(Base):
    __tablename__ = "credential_records"

    integration: Mapped[str] = mapped_column(String(32), primary_key=True)
    account_id: Mapped[UUID] = mapped_column(
        ForeignKey("email_accounts.id"), primary_key=True
    )
    envelope_version: Mapped[int]
    ciphertext: Mapped[bytes] = mapped_column(LargeBinary)
    revision: Mapped[int] = mapped_column(BigInteger)


class CredentialKeyCheckRow(Base):
    __tablename__ = "credential_key_checks"

    id: Mapped[int] = mapped_column(primary_key=True)
    encryption_key_check: Mapped[bytes] = mapped_column(LargeBinary)
    deployment_challenge: Mapped[UUID]


class TaskRow(Base):
    __tablename__ = "tasks"
    __table_args__ = (
        CheckConstraint("owner_id > 0", name="ck_tasks_owner"),
        CheckConstraint(
            "(task_type = 'reminder' AND email_account_id IS NULL "
            "AND reminder_text IS NOT NULL AND length(btrim(reminder_text)) > 0) OR "
            "(task_type = 'email_monitor' AND email_account_id IS NOT NULL AND reminder_text IS NULL)",
            name="ck_tasks_type",
        ),
        CheckConstraint("length(btrim(name)) > 0", name="ck_tasks_name"),
        CheckConstraint("state IN ('enabled', 'paused')", name="ck_tasks_state"),
        CheckConstraint(
            "(frequency = 'interval' AND interval_minutes IS NOT NULL AND "
            "interval_minutes > 0 AND weekday IS NULL AND local_time IS NULL "
            "AND time_zone IS NULL) OR "
            "(frequency IN ('daily', 'weekly') AND interval_minutes IS NULL AND "
            "local_time IS NOT NULL AND local_time < TIME '24:00' AND "
            "EXTRACT(SECOND FROM local_time) = 0 AND time_zone IS NOT NULL AND "
            "length(time_zone) > 0 AND ((frequency = 'daily' AND weekday IS NULL) OR "
            "(frequency = 'weekly' AND weekday IS NOT NULL AND weekday BETWEEN 1 AND 7)))",
            name="ck_tasks_schedule",
        ),
        Index("ix_tasks_owner_id_id", "owner_id", "id"),
        Index(
            "ix_tasks_enabled_email_account",
            "email_account_id",
            unique=True,
            postgresql_where=text("task_type = 'email_monitor' AND state = 'enabled'"),
        ),
        Index(
            "ix_tasks_next_due_at_id",
            "next_due_at",
            "id",
            postgresql_where=text("next_due_at IS NOT NULL"),
        ),
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    owner_id: Mapped[int] = mapped_column(BigInteger)
    task_type: Mapped[str] = mapped_column(String(16))
    email_account_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("email_accounts.id", name="fk_tasks_email_account")
    )
    name: Mapped[str] = mapped_column(String(80))
    reminder_text: Mapped[str | None] = mapped_column(String(400))
    frequency: Mapped[str] = mapped_column(String(8))
    interval_minutes: Mapped[int | None] = mapped_column(Integer)
    weekday: Mapped[int | None] = mapped_column(SmallInteger)
    local_time: Mapped[time | None] = mapped_column(Time)
    time_zone: Mapped[str | None] = mapped_column(String(64))
    state: Mapped[str] = mapped_column(String(7))
    next_due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    def schedule(self) -> Schedule:
        return Schedule(
            Frequency(self.frequency),
            self.interval_minutes,
            self.weekday,
            self.local_time,
            self.time_zone,
        )

    def definition(
        self,
        delivery: DeliveryState = DeliveryState.UNAUTHORIZED,
        email: EmailTarget | None = None,
        hold_reason: str | None = None,
    ) -> Task:
        return Task(
            self.id,
            Definition(self.name, self.reminder_text or "", self.schedule(), email),
            State(self.state),
            delivery,
            hold_reason,
        )


class ReceiptRow(Base):
    __tablename__ = "mutation_receipts"

    delivery_key: Mapped[str] = mapped_column(String(71), primary_key=True)


class GrantRow(Base):
    __tablename__ = "reminder_delivery_grants"
    __table_args__ = (
        CheckConstraint(
            "actor_id > 0 AND bot_id > 0 AND chat_id > 0 AND "
            "((action = 'send_reminder' AND email_account_id IS NULL AND account_generation IS NULL) OR "
            "(action IN ('email_read_notify', 'email_classify_notify') AND email_account_id IS NOT NULL "
            "AND account_generation IS NOT NULL AND account_generation > 0))",
            name="ck_reminder_delivery_grants_scope",
        ),
        CheckConstraint(
            "(held_at IS NULL) = (hold_reason IS NULL)",
            name="ck_reminder_delivery_grants_hold",
        ),
    )

    task_id: Mapped[UUID] = mapped_column(
        Uuid(), ForeignKey("tasks.id", ondelete="CASCADE"), primary_key=True
    )
    id: Mapped[UUID] = mapped_column(Uuid(), unique=True)
    actor_id: Mapped[int] = mapped_column(BigInteger())
    bot_id: Mapped[int] = mapped_column(BigInteger())
    chat_id: Mapped[int] = mapped_column(BigInteger())
    action: Mapped[str] = mapped_column(String(24))
    email_account_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("email_accounts.id", name="fk_delivery_grants_email_account")
    )
    account_generation: Mapped[int | None] = mapped_column(BigInteger)
    authorized_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    held_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    hold_reason: Mapped[str | None] = mapped_column(String(40))


class OccurrenceRow(Base):
    __tablename__ = "scheduled_occurrences"
    __table_args__ = (
        CheckConstraint(
            "actor_id > 0 AND length(btrim(task_type)) > 0",
            name="ck_scheduled_occurrences_actor_type",
        ),
        CheckConstraint(
            "status IN ('ready', 'claimed', 'dispatching', 'retry_wait', 'delivered', 'failed', 'canceled', 'missed', 'review_required', 'completed')",
            name="ck_scheduled_occurrences_status",
        ),
        CheckConstraint(
            "(claim_token IS NOT NULL) = (status IN ('claimed', 'dispatching')) AND (claim_until IS NOT NULL) = (claim_token IS NOT NULL)",
            name="ck_scheduled_occurrences_claim",
        ),
        CheckConstraint(
            "(ready_at IS NOT NULL) = (status IN ('ready', 'retry_wait'))",
            name="ck_scheduled_occurrences_ready",
        ),
        CheckConstraint(
            "(reason IS NOT NULL) = (status IN ('failed', 'canceled', 'missed', 'review_required', 'completed'))",
            name="ck_scheduled_occurrences_reason",
        ),
        UniqueConstraint("task_id", "due_at", name="uq_scheduled_occurrences_due"),
        Index(
            "ix_scheduled_occurrences_open_task",
            "task_id",
            unique=True,
            postgresql_where=text(
                "status IN ('ready', 'claimed', 'dispatching', 'retry_wait')"
            ),
        ),
        Index(
            "ix_scheduled_occurrences_ready",
            "actor_id",
            "ready_at",
            "id",
            postgresql_where=text("ready_at IS NOT NULL"),
        ),
        Index(
            "ix_scheduled_occurrences_expiry",
            "actor_id",
            "claim_until",
            "id",
            postgresql_where=text("claim_until IS NOT NULL"),
        ),
    )

    id: Mapped[UUID] = mapped_column(Uuid(), primary_key=True)
    task_id: Mapped[UUID] = mapped_column(Uuid())
    task_type: Mapped[str] = mapped_column(String(64))
    grant_id: Mapped[UUID] = mapped_column(Uuid())
    actor_id: Mapped[int] = mapped_column(BigInteger())
    due_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(20))
    claim_token: Mapped[UUID | None] = mapped_column(Uuid())
    claim_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ready_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    reason: Mapped[str | None] = mapped_column(String(40))


class AttemptRow(Base):
    __tablename__ = "execution_attempts"
    __table_args__ = (
        CheckConstraint("number BETWEEN 1 AND 3", name="ck_execution_attempts_number"),
        CheckConstraint(
            "status IN ('dispatching', 'delivered', 'temporary_rejection', 'permanent_rejection', 'uncertain')",
            name="ck_execution_attempts_status",
        ),
        CheckConstraint(
            "(finished_at IS NULL) = (status = 'dispatching') AND (finished_at IS NULL OR finished_at >= started_at)",
            name="ck_execution_attempts_finished",
        ),
        CheckConstraint(
            "(provider_reference IS NOT NULL) = (status = 'delivered') AND (provider_reference IS NULL OR length(btrim(provider_reference)) > 0)",
            name="ck_execution_attempts_reference",
        ),
        CheckConstraint(
            "(reason IS NOT NULL) = (status IN ('temporary_rejection', 'permanent_rejection', 'uncertain'))",
            name="ck_execution_attempts_reason",
        ),
    )

    occurrence_id: Mapped[UUID] = mapped_column(
        Uuid(), ForeignKey("scheduled_occurrences.id"), primary_key=True
    )
    number: Mapped[int] = mapped_column(SmallInteger(), primary_key=True)
    batch_id: Mapped[UUID | None] = mapped_column(
        ForeignKey(
            "mail_notification_batches.id", name="fk_execution_attempts_mail_batch"
        )
    )
    dispatch_token: Mapped[UUID] = mapped_column(Uuid(), unique=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(22))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    provider_reference: Mapped[str | None] = mapped_column(String(64))
    reason: Mapped[str | None] = mapped_column(String(40))


class MailboxSyncRow(Base):
    __tablename__ = "mailbox_sync_state"
    __table_args__ = (
        CheckConstraint(
            "mailbox = 'INBOX' AND revision > 0 "
            "AND uidvalidity BETWEEN 1 AND 4294967295 AND scanned_through BETWEEN 0 AND 4294967295 "
            "AND (observed_uidvalidity IS NULL OR observed_uidvalidity BETWEEN 1 AND 4294967295) "
            "AND (reset_uidvalidity IS NULL OR "
            "(observed_uidvalidity IS NOT NULL AND reset_uidvalidity = observed_uidvalidity))",
            name="ck_mailbox_sync_cursor",
        ),
    )

    task_id: Mapped[UUID] = mapped_column(
        ForeignKey("tasks.id", ondelete="CASCADE"), primary_key=True
    )
    account_id: Mapped[UUID] = mapped_column(ForeignKey("email_accounts.id"))
    mailbox: Mapped[str] = mapped_column(String(8))
    uidvalidity: Mapped[int] = mapped_column(BigInteger)
    scanned_through: Mapped[int] = mapped_column(BigInteger)
    revision: Mapped[int] = mapped_column(BigInteger)
    observed_uidvalidity: Mapped[int | None] = mapped_column(BigInteger)
    reset_uidvalidity: Mapped[int | None] = mapped_column(BigInteger)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class MailBatchRow(Base):
    __tablename__ = "mail_notification_batches"
    __table_args__ = (
        CheckConstraint(
            "uidvalidity BETWEEN 1 AND 4294967295 AND scan_from BETWEEN 1 AND scan_through "
            "AND scan_through <= 4294967295 AND scan_through - scan_from < 256 "
            "AND message_count BETWEEN 1 AND scan_through - scan_from + 1 "
            "AND attempt_count BETWEEN 0 AND 3 AND ((attempt_count = 0) = (first_dispatch_at IS NULL))",
            name="ck_mail_batch_bounds",
        ),
        CheckConstraint(
            "status IN ('pending', 'dispatching', 'delivered', 'failed', 'canceled', 'uncertain') "
            "AND ((status IN ('pending','dispatching')) = (pending_uids IS NOT NULL)) "
            "AND (pending_uids IS NULL OR cardinality(pending_uids) = message_count) "
            "AND ((status IN ('failed','canceled','uncertain')) = (reason IS NOT NULL)) "
            "AND (status NOT IN ('dispatching','delivered','uncertain') OR attempt_count > 0) "
            "AND (ready_at IS NULL OR status = 'pending')",
            name="ck_mail_batch_status",
        ),
        Index(
            "ix_mail_batches_active_task",
            "task_id",
            unique=True,
            postgresql_where=text("status IN ('pending','dispatching')"),
        ),
        Index(
            "ix_mail_batches_dispatching_account",
            "account_id",
            postgresql_where=text("status = 'dispatching'"),
        ),
        Index(
            "ix_mail_batches_deferred_classification",
            "task_id",
            "classification_grant_id",
            "uidvalidity",
            "scan_from",
            postgresql_where=text(
                "status = 'delivered' AND classification_grant_id IS NOT NULL"
            ),
        ),
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    task_id: Mapped[UUID] = mapped_column(Uuid)
    account_id: Mapped[UUID] = mapped_column(ForeignKey("email_accounts.id"))
    originating_occurrence_id: Mapped[UUID] = mapped_column(
        ForeignKey("scheduled_occurrences.id"), unique=True
    )
    classification_grant_id: Mapped[UUID | None] = mapped_column(Uuid)
    uidvalidity: Mapped[int] = mapped_column(BigInteger)
    scan_from: Mapped[int] = mapped_column(BigInteger)
    scan_through: Mapped[int] = mapped_column(BigInteger)
    message_count: Mapped[int] = mapped_column(SmallInteger)
    pending_uids: Mapped[list[int] | None] = mapped_column(ARRAY(BigInteger))
    status: Mapped[str] = mapped_column(String(16))
    first_dispatch_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ready_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    attempt_count: Mapped[int] = mapped_column(SmallInteger)
    reason: Mapped[str | None] = mapped_column(String(40))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class PromptVersionRow(Base):
    __tablename__ = "email_prompt_versions"
    __table_args__ = (UniqueConstraint("capability", "version"),)

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    capability: Mapped[str] = mapped_column(String(14))
    version: Mapped[str] = mapped_column(String(64))
    instructions: Mapped[str] = mapped_column(Text)
    actor: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )


class EmailClassificationRow(Base):
    __tablename__ = "email_classifications"
    __table_args__ = (
        Index("ix_email_classifications_batch", "batch_id"),
        Index(
            "ix_email_classifications_expiry",
            "summary_expires_at",
            postgresql_where=text("summary IS NOT NULL"),
        ),
    )
    task_id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    account_id: Mapped[UUID] = mapped_column(
        ForeignKey("email_accounts.id"), primary_key=True
    )
    uidvalidity: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    uid: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    batch_id: Mapped[UUID] = mapped_column(ForeignKey("mail_notification_batches.id"))
    status: Mapped[str] = mapped_column(String(16))
    category: Mapped[str | None] = mapped_column(String(20))
    reason: Mapped[str | None] = mapped_column(String(40))
    summary: Mapped[str | None] = mapped_column(String(240))
    summary_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    attempt_count: Mapped[int] = mapped_column(Integer)
    first_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ready_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    attempt_token: Mapped[UUID | None] = mapped_column(Uuid)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    model_id: Mapped[str | None] = mapped_column(String(128))
    model_duration_ms: Mapped[int | None] = mapped_column(BigInteger)
    prompt_version_id: Mapped[int | None] = mapped_column(
        ForeignKey("email_prompt_versions.id")
    )


class RecoveryEpisodeRow(Base):
    __tablename__ = "email_recovery_episodes"
    __table_args__ = (
        CheckConstraint(
            "account_generation > 0 AND actor_id > 0 AND bot_id > 0 AND chat_id > 0",
            name="ck_email_recovery_scope",
        ),
        CheckConstraint(
            "operation IN ('imap', 'classification') AND "
            "(operation = 'imap') = (occurrence_id IS NOT NULL)",
            name="ck_email_recovery_operation",
        ),
        CheckConstraint(
            "state IN ('active', 'recovered', 'stopped') AND "
            "(state = 'active') = (next_retry_at IS NOT NULL) AND "
            "(state = 'active') = (closed_at IS NULL) AND "
            "(state = 'recovered') = (recovered_at IS NOT NULL) AND "
            "(recovered_at IS NULL OR recovered_at = closed_at) AND "
            "first_failed_at <= last_failed_at AND "
            "(closed_at IS NULL OR closed_at >= last_failed_at) AND "
            "failure_count >= 0 AND retry_count >= 0 AND "
            "(state = 'stopped' OR failure_count > 0)",
            name="ck_email_recovery_state",
        ),
        CheckConstraint(
            "(claim_token IS NULL) = (lease_until IS NULL) AND "
            "(claim_token IS NULL OR (state = 'active' AND operation = 'classification'))",
            name="ck_email_recovery_claim",
        ),
        Index(
            "uq_email_recovery_active",
            "task_id",
            "operation",
            unique=True,
            postgresql_where=text("state = 'active'"),
        ),
        Index(
            "ix_email_recovery_due",
            "actor_id",
            "bot_id",
            "next_retry_at",
            postgresql_where=text("state = 'active' AND operation = 'classification'"),
        ),
        Index("ix_email_recovery_binding", "task_id", "grant_id", "operation"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    occurrence_id: Mapped[UUID | None]
    task_id: Mapped[UUID]
    account_id: Mapped[UUID]
    grant_id: Mapped[UUID]
    account_generation: Mapped[int] = mapped_column(BigInteger)
    actor_id: Mapped[int] = mapped_column(BigInteger)
    bot_id: Mapped[int] = mapped_column(BigInteger)
    chat_id: Mapped[int] = mapped_column(BigInteger)
    operation: Mapped[str] = mapped_column(String(16))
    state: Mapped[str] = mapped_column(String(12))
    safe_reason: Mapped[str] = mapped_column(String(40))
    failure_count: Mapped[int] = mapped_column(BigInteger)
    retry_count: Mapped[int] = mapped_column(BigInteger)
    first_failed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_failed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    next_retry_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    recovered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    claim_token: Mapped[UUID | None]
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class MissedRow(Base):
    __tablename__ = "missed_occurrence_summaries"
    __table_args__ = (
        CheckConstraint(
            "length(btrim(task_type)) > 0", name="ck_missed_occurrence_summaries_type"
        ),
        CheckConstraint(
            "(kind = 'overdue' AND first_due_at IS NOT NULL AND cutoff_at IS NOT NULL AND cutoff_at > first_due_at AND first_local_slot IS NULL AND last_local_slot IS NULL AND time_zone IS NULL) OR (kind = 'local_time_gap' AND first_due_at IS NULL AND cutoff_at IS NULL AND first_local_slot IS NOT NULL AND last_local_slot IS NOT NULL AND last_local_slot >= first_local_slot AND time_zone IS NOT NULL)",
            name="ck_missed_occurrence_summaries_bounds",
        ),
    )

    id: Mapped[UUID] = mapped_column(Uuid(), primary_key=True)
    task_id: Mapped[UUID] = mapped_column(Uuid())
    task_type: Mapped[str] = mapped_column(String(64))
    grant_id: Mapped[UUID] = mapped_column(Uuid())
    kind: Mapped[str] = mapped_column(String(16))
    first_due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cutoff_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    first_local_slot: Mapped[datetime | None] = mapped_column(DateTime())
    last_local_slot: Mapped[datetime | None] = mapped_column(DateTime())
    time_zone: Mapped[str | None] = mapped_column(String(64))
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


def record_local_gap(
    session: AsyncSession, task: TaskRow, grant: GrantRow, gap: LocalGap, now: datetime
) -> None:
    session.add(
        MissedRow(
            id=uuid4(),
            task_id=task.id,
            task_type=task.task_type,
            grant_id=grant.id,
            kind="local_time_gap",
            first_local_slot=gap.first,
            last_local_slot=gap.last,
            time_zone=gap.zone,
            recorded_at=now,
        )
    )


class SmtpProfileRow(Base):
    __tablename__ = "email_smtp_profiles"

    account_id: Mapped[UUID] = mapped_column(
        ForeignKey("email_accounts.id"), primary_key=True
    )
    host: Mapped[str] = mapped_column(String(253))
    port: Mapped[int]
    tls_mode: Mapped[str] = mapped_column(String(12))
    from_address: Mapped[str] = mapped_column(String(254))
    login: Mapped[str] = mapped_column(String(254))
    credential_mode: Mapped[str] = mapped_column(String(8))
    enabled: Mapped[bool]
    revision: Mapped[int] = mapped_column(BigInteger)
    credential_revision: Mapped[int] = mapped_column(BigInteger)


class OutboundJobRow(Base):
    __tablename__ = "outbound_email_jobs"
    __table_args__ = (
        Index(
            "ix_outbound_eligible",
            "eligible_until",
            "id",
            postgresql_where=text("state IN ('queued','claimed')"),
        ),
        Index(
            "ix_outbound_lease",
            "lease_until",
            "id",
            postgresql_where=text("state IN ('claimed','permitted')"),
        ),
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    receipt_key: Mapped[str] = mapped_column(
        ForeignKey("mutation_receipts.delivery_key"), unique=True
    )
    actor_id: Mapped[int] = mapped_column(BigInteger)
    chat_id: Mapped[int] = mapped_column(BigInteger)
    bot_id: Mapped[int] = mapped_column(BigInteger)
    account_id: Mapped[UUID] = mapped_column(ForeignKey("email_accounts.id"))
    account_generation: Mapped[int] = mapped_column(BigInteger)
    profile_revision: Mapped[int] = mapped_column(BigInteger)
    credential_revision: Mapped[int] = mapped_column(BigInteger)
    state: Mapped[str] = mapped_column(String(12))
    safe_reason: Mapped[str | None] = mapped_column(String(40))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    eligible_until: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    settled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    claim_token: Mapped[UUID | None]
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reply_draft_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("email_reply_drafts.id"), unique=True
    )


class OutboundPayloadRow(Base):
    __tablename__ = "outbound_email_payloads"

    job_id: Mapped[UUID] = mapped_column(
        ForeignKey("outbound_email_jobs.id"), primary_key=True
    )
    from_address: Mapped[str] = mapped_column(String(254))
    recipients: Mapped[list[str]] = mapped_column(ARRAY(String(254)))
    subject: Mapped[str] = mapped_column(String(512))
    body: Mapped[str] = mapped_column(Text)
    in_reply_to: Mapped[str | None] = mapped_column(Text)
    references: Mapped[list[str] | None] = mapped_column(ARRAY(Text))


class OutboundAttemptRow(Base):
    __tablename__ = "outbound_email_attempts"
    __table_args__ = (
        Index(
            "uq_outbound_data_permit",
            "job_id",
            unique=True,
            postgresql_where=text("data_permitted_at IS NOT NULL"),
        ),
    )

    job_id: Mapped[UUID] = mapped_column(
        ForeignKey("outbound_email_jobs.id"), primary_key=True
    )
    attempt_number: Mapped[int] = mapped_column(primary_key=True)
    claim_token: Mapped[UUID] = mapped_column(unique=True)
    phase: Mapped[str] = mapped_column(String(12))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    data_permitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    safe_reason: Mapped[str | None] = mapped_column(String(40))
