# Research: Tool Calling and Task Management

## Phase 0 decisions

| Decision | Rationale | Alternatives considered |
| --- | --- | --- |
| One Responses function proposal and one application dispatch | The five operations are local management actions and each produces a typed result. Disable parallel calls and validate again locally. App rendering prevents free-form provider text from becoming a task confirmation. [OpenAI function calling](https://developers.openai.com/api/docs/guides/function-calling) · [Responses create](https://developers.openai.com/api/reference/resources/responses/methods/create) | Multi-step tool loops and agent frameworks add calls, state and failure paths without a current need. |
| Pydantic v2 validation outside the provider | Strict types and forbidden extra keys protect the dispatcher. Validate lexical formats and cross-field recurrence rules explicitly. Use nullable wire fields for missing details where appropriate. [Pydantic strict validation](https://pydantic.dev/docs/validation/latest/concepts/strict_mode/) | SDK-only validation cannot enforce local business rules or access. |
| Stable message delivery key scoped to bot and chat | Telegram documents a message ID as unique inside its chat and documents that the update ID can restart at a random value after inactivity. This feature accepts original text messages only. [Telegram Update and Message](https://core.telegram.org/bots/api#update) | Update ID alone is a poor indefinite receipt key. Hashing message text would conflate distinct requests. |
| Durable receipt and mutation in one transaction | Inserting a unique receipt with conflict handling before the write handles concurrent and restart replays. A separate receipt survives deletion. [PostgreSQL INSERT](https://www.postgresql.org/docs/18/sql-insert.html) · [Transaction isolation](https://www.postgresql.org/docs/18/transaction-iso.html) | In-memory deduplication loses replay protection on restart; putting the key on the task loses it on delete. |
| Async SQLAlchemy and psycopg runtime, sync Alembic CLI | Fit the existing async bot and keep migrations an explicit operator step. The same driver supports both connections. [SQLAlchemy psycopg](https://docs.sqlalchemy.org/en/20/dialects/postgresql.html#module-sqlalchemy.dialects.postgresql.psycopg) · [Alembic tutorial](https://alembic.sqlalchemy.org/en/latest/tutorial.html) | A new worker or async migration runner offers no benefit for this increment. |
| PostgreSQL-only Compose service and real PostgreSQL CI tests | A named volume persists development data. CI supplies a disposable service for real transaction and migration behavior. Unit tests remain credential- and service-free. [Compose startup order](https://docs.docker.com/compose/how-tos/startup-order/) · [Compose volumes](https://docs.docker.com/reference/compose-file/volumes/) · [GitHub Actions PostgreSQL services](https://docs.github.com/en/actions/tutorials/use-containerized-services/create-postgresql-service-containers) | SQLite and mocks do not exercise PostgreSQL conflict and locking behavior. |
| Intervals plus daily or weekly local-time definitions | Normalize whole minutes or hours to an integer duration. Require explicit IANA zones for calendar schedules. Include tzdata for Windows portability. [Python zoneinfo](https://docs.python.org/3.13/library/zoneinfo.html) | Cron, arbitrary recurrence rules, and inferred zones create unnecessary semantics. |

## Explicit confirmation

Use an exact `/confirm` reply to the app-authored preview. Authenticate its complete body and
trusted scope with Python HMAC and a random process key. A process-local consumed set covers
accepted attempts including failures. The transactional receipt still deduplicates committed
effects by original proposal delivery. Telegram exposes the original same-chat reply message.
[Telegram Message](https://core.telegram.org/bots/api#message) · [Python HMAC](https://docs.python.org/3.13/library/hmac.html) · [Python secrets](https://docs.python.org/3.13/library/secrets.html)

A pending-proposal database table would add writes to ordinary proposal turns. A pending
in-memory draft would still let misclassified questions alter application state. Signed stateless
previews give every mutation a reviewable exact representation while keeping proposal turns
read-only. An inline callback, persistent signing key and new service are unnecessary for one
bot process.

## Review decisions

The dedicated opt-in task mode and the five-minute confirmation window are proposals for
approval. Interval, daily and weekly definitions are supported. Daily and weekly require an
explicit time zone. In task mode a clarification asks for a full restatement, and task
results are application-authored. Existing ordinary chat remains available in conversation mode.
A mixed task and open-ended chat mode would need a separate design for routing and task claims.
DST and missed occurrences are scheduler policy. No scheduler behavior is assumed.
