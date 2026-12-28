# Final architecture and readability review

The refactor established provider and persistence packages across the Bot,
Worker, and prompt workflows. Slice 9C moved the last application transaction
owners into `persistence/`. The original checkout's staged proposal and
inventory were preserved. The [PostgreSQL inventory](database-operation-inventory.md)
records the current transaction owners, deployment exceptions and debugger breakpoints.

## Compliance with the approved proposal and AGENTS.md

| Area | Finding |
| --- | --- |
| Bot and Worker roles | Telegram authorization, command routing, confirmation and presentation remain in Bot. Scheduling, mail workflows, and retries remain in Worker. The two processes retain separate launch paths. |
| Provider boundary | OpenAI, IMAP, SMTP, and Telegram notification delivery are under `integrations/`. Each adapter can import without Bot, Worker, or SQLAlchemy. Bot polling remains in its runtime. |
| Database ownership | Task scheduling and commands, monitoring, classification, reply execution, conversation context/results, and prompt persistence have feature-named locations. Recovery and locked reply authorization moved intact in slice 9. Slice 9B moved account, credential, and SMTP profile stores. Slice 9C moved both outbound stores and the Bot reply store. Cross-feature operations keep their original transaction boundaries and locking. |
| ORM and Alembic | All 31 mappings use one declarative Base. Alembic now registers mapping groups explicitly and uses the canonical `Base.metadata`. Slice 9A located all mappings and database infrastructure under `persistence/`. Migrations and grants retain their existing files. |
| Feature navigation | The shallow hybrid exists in practice. Workflows still live under the process that owns them, and prompt orchestration remains at the package root. The previously proposed top-level `tasks/`, `email/`, `conversation/`, `prompts/`, and `operators/` packages are deferred. |
| Contracts and compatibility | Legacy Bot/Worker launch modules and the IMAP/SMTP child modules remain supported entry points. The credential import command still has an operator role. The two obsolete recovery and reply-authorization paths were removed after callers were migrated. |

## Readability findings and follow-up boundaries

- **Large flows.** `TaskManagement.propose` spans 163 source lines, `ConversationalReplies._interact` spans 119, and Bot `handle_update` spans 114. Extract steps only where branch order can be verified. Generalized handler registries would add indirection to these paths. `PostgresScheduledStore._classification_transaction` still returns related values positionally. Improve the names where those values are unpacked before considering another type.
- **Repeated checks and similar writes.** Reply paths repeat actor/chat/bot comparison in places that also check grants or exact revisions. Verify that scope tuples have the same ordering and semantics before sharing a helper. Bot and Worker sender validation and enrollment writes have different role or execution constraints. Keep both paths explicit until equivalence is demonstrated.
- **Remaining low-level names.** SQL aliases such as `ep` and `row` are still easy to confuse in multi-record transactions. Slice 9 names the potentially mutating recovery lookup `lock_recovery_episode_and_close_if_stale`. The breakpoint inventory identifies the surrounding reads and durable writes.

All proposed larger moves are for separate review. No schema change is needed for the moves described here.

## Before and after

| Measure | Feature 015 baseline `a7bb111` | After slice 8 `3807682` | After slice 9 `f3d59bf` | After slice 9A `4e1e283` | After slice 9B `fa90f03` | After slice 9C |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Production Python modules | 67 | 88 | 88 | 93 | 95 | 96 |
| Physical lines in production Python | 16,420 | 17,176 | 17,203 | 17,351 | 17,409 | 17,480 |
| Python modules under `persistence/` | 0 | 21 | 23 | 31 | 34 | 37 |
| Python modules under `integrations/` | 0 | 8 | 8 | 8 | 8 | 8 |
| Modules outside `persistence/` with query constructors, SQL expressions, or session operations | 23 | 12 | 10 | 6 | 3 | 0 |
| ORM table mappings under `persistence/` | 0 of 31 | 4 of 31 | 4 of 31 | 31 of 31 | 31 of 31 | 31 of 31 |

Counts cover all `.py` files under `src/eshopi_agent/`, including package
initializers and entry points. The database count uses AST scans for imported
SQL constructors and explicit session operations, then direct inspection of the
matching modules. It includes mapping expressions and excludes exceptions and
type-only imports. The extra modules make ownership easier to locate while
retaining the existing behavior and process boundaries.

## Final production tree

```text
src/eshopi_agent/
|-- bot/
|   |-- __init__.py
|   |-- __main__.py
|   |-- communication.py
|   |-- conversation.py
|   |-- conversational_email_replies.py
|   |-- email_reply_commands.py
|   |-- reply_messages.py
|   |-- result_notifications.py
|   |-- runtime.py
|   |-- smtp_email_tools.py
|   |-- task_confirmation.py
|   |-- task_management.py
|   |-- task_tools.py
|   +-- tools.py
|-- integrations/
|   |-- __init__.py
|   |-- imap.py
|   |-- openai_classification.py
|   |-- openai_reply.py
|   |-- openai_text.py
|   |-- smtp.py
|   |-- telegram_delivery.py
|   +-- telegram_identity.py
|-- persistence/
|   |-- conversation/
|   |   |-- __init__.py
|   |   |-- context.py
|   |   |-- models.py
|   |   |-- result_notifications.py
|   |   +-- result_sources.py
|   |-- email/
|   |   |-- __init__.py
|   |   |-- account_models.py
|   |   |-- accounts.py
|   |   |-- classification.py
|   |   |-- credentials.py
|   |   |-- draft_feedback.py
|   |   |-- monitoring.py
|   |   |-- monitoring_models.py
|   |   |-- outbound_execution.py
|   |   |-- outbound_models.py
|   |   |-- outbound_queue.py
|   |   |-- recovery.py
|   |   |-- reply_authorization.py
|   |   |-- reply_execution.py
|   |   |-- reply_models.py
|   |   |-- reply_requests.py
|   |   |-- reply_store.py
|   |   |-- sender.py
|   |   +-- smtp_profiles.py
|   |-- prompts/
|   |   |-- __init__.py
|   |   |-- feedback_evidence.py
|   |   |-- models.py
|   |   +-- versions.py
|   |-- tasks/
|   |   |-- __init__.py
|   |   |-- attempt_models.py
|   |   |-- models.py
|   |   |-- run_state.py
|   |   |-- scheduling.py
|   |   +-- task_commands.py
|   |-- __init__.py
|   |-- base.py
|   +-- database.py
|-- shared/
|   |-- __init__.py
|   |-- classification.py
|   |-- conversation_views.py
|   |-- delivery.py
|   |-- email_accounts.py
|   |-- email_execution.py
|   |-- email_message.py
|   |-- email_recovery.py
|   |-- email_reply.py
|   |-- outbound_email.py
|   |-- reply_facts.py
|   |-- reply_rendering.py
|   |-- scheduling.py
|   |-- tasks.py
|   +-- text_generation.py
|-- worker/
|   |-- __init__.py
|   |-- __main__.py
|   |-- credential_admin.py
|   |-- credential_crypto.py
|   |-- email_accounts.py
|   |-- email_classification.py
|   |-- email_imap.py
|   |-- email_monitor.py
|   |-- email_reply_service.py
|   |-- execution.py
|   |-- outbound_email_service.py
|   |-- retry_policy.py
|   |-- runtime.py
|   +-- smtp_transport.py
|-- __init__.py
|-- prompt_eval.py
|-- prompt_eval_cases.py
|-- prompt_improvement.py
|-- prompt_ops.py
|-- prompt_types.py
|-- scheduled_worker.py
+-- telegram_bot.py
```

## Slice 9 verification

- Locked dependency and Python 3.13.18 checks, Ruff and mypy passed.
- The default suite passed **315** tests. The PostgreSQL suite passed **72** tests,
  including migration and Alembic schema-drift checks. A focused PostgreSQL run
  passed **16** recovery, authorization, and role regressions.
- All **88** production modules imported from the wheel, and all **31** mapped
  tables registered. Bot, Worker, operator CLI, and both child module paths
  passed offline checks. The VS Code launch targets and PowerShell wrappers
  were checked without opening an interactive debugger or reading credentials.

## Slice 9A verification

- Locked dependency and Python 3.13.18 checks, Ruff, mypy, **315** default tests,
  and **72** PostgreSQL integration tests passed. The focused ORM, migration,
  and restricted-role run passed **22** tests.
- All production wheel imports and isolated imports of each model group passed.
  All **31** table definitions, indexes, and foreign keys produced the same
  PostgreSQL DDL as slice 9. Database infrastructure and the restricted
  account-lock implementation matched the approved revision.
- Alembic reports the existing head, `0013_prompt_improvement`. Integration
  tests passed fresh and populated migrations and schema-drift checks.

## Slice 9B verification

- Locked dependency and Python 3.13.18 checks, Ruff, mypy, **315** default tests,
  and **72** PostgreSQL integration tests passed.
- Focused runs passed **24** security and launcher tests and **18** PostgreSQL
  tests. Coverage included role restrictions, stale revision rejection,
  account generation tracking, and rollback of shared password replacement
  when the second credential write fails.
- All **95** production modules imported from the wheel with all **31** mapped
  tables. Both operator CLI entry points and the Bot's credential import
  boundary passed offline checks. Alembic still reports `0013_prompt_improvement`.

## Slice 9C verification

- Locked dependency and Python 3.13.18 checks, Ruff, mypy, **315** default tests,
  and **72** PostgreSQL integration tests passed. Focused runs passed **57**
  application tests and **14** PostgreSQL tests covering outbound approvals,
  exact draft revisions, rollback, SMTP dispatch fencing, and delivery recovery.
- All **96** modules imported from the wheel and all **31** mapped tables
  registered. Alembic still reports `0013_prompt_improvement`. Public entry
  points, both child protocols, VS Code launch targets, and Bot credential
  import isolation passed offline checks.
- The production audit found no direct SQL, ORM writes, or application session
  owners outside `persistence/`. The
  [database boundary audit](database-operation-inventory.md#database-boundary-audit)
  records the deployment and launch exceptions.

## Final manual E2E verification

The operator reported successful startup, scheduler delivery and restart,
mailbox monitoring and AI classification, reply generation and feedback,
confirmed SMTP delivery, and prompt improvement on **2026-12-28**. The
[manual E2E record](e2e-test-plan.md#final-architecture-refactor-e2e) contains
the case-level observations, SQL checks, and debugger breakpoints.

Manual authorization revocation, stale approvals and replay, ambiguous
commits, SMTP failure recovery, and explicit prompt activation or restore
remain **NOT RUN**. The manual record lists the corresponding automated
coverage and the other unexecuted checks.
