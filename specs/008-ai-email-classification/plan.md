# Implementation Plan: AI Email Classification

**Branch** 008-ai-email-classification | **Spec** [Approved specification](spec.md)

**Status** Approved and implemented. Local QA passed. Live validation is pending.

## Summary

Extend the existing email monitor with separately authorized classification. The
scheduled worker discovers UIDs, retrieves bounded content for the selected messages,
and saves structured classifications and validated summaries. The existing Telegram
delivery flow sends a category digest with AI-generated summaries for Important and
Requires response. Count-only monitors keep their current behavior.

## Technical Context

| Area | Design |
| --- | --- |
| Runtime | Retain pinned Python, PostgreSQL, SQLAlchemy, Alembic, Pydantic, OpenAI SDK and the existing Telegram SDK. Add no library or service. |
| Bot | Confirm explicit enable or disable requests for an existing monitor, with the alias, current grant identity, private destination and content scope bound to confirmation. No content or summary reads in the bot process. |
| Worker | Reuse the scheduler and current account credential boundary. Add a content-read adapter, a classification service and a stateless structured OpenAI adapter inside worker. Keep the service independent of the model SDK. |
| Storage | Extend the existing mail batch with a nullable issuing classification grant ID and add one outcome/work table. Use additive Alembic changes and worker-only access to outcome rows. |
| Testing | Reuse the locked QA harness, PostgreSQL role and concurrency fixtures, and mock adapters for ordinary CI. Run the separate synthetic classification pilot when authorized against the chosen model. |

## Execution flow

1. **Authorize.** Keep current count-only grants unchanged. Confirm an explicit switch
   of the selected monitor to classification. Reject activation while an earlier
   count-only batch is pending or dispatching and ask the user to retry after it
   settles. Reuse the saved cursor. Without a baseline, establish it without triage.
   Keep the existing per-account generation and task, actor, bot and chat checks.
2. **Discover.** Reuse the read-only UID discovery window. In classification mode,
   select at most the first five matching UIDs per batch. If more match, advance only
   through the fifth selected UID. Otherwise advance through the scanned window,
   including sparse or empty ranges. Commit the cursor, originating grant identity and
   one work row per selected UID together. Continue the backlog on later occurrences.
3. **Read and classify.** Under the current scheduler claim, choose due work from the
   pending batch before permitting delivery. Recheck the grant and claim before the
   exact-UID content read, then again before recording model submission intent. Verify
   the mailbox namespace before fetching content. Keep bounded raw content in memory
   and discard it after processing. Make all external calls outside transactions.
4. **Persist.** Save the category, accepted summary or safe omission reason only if
   the attempt token, lease and original grant still match. Leave unsettled items
   under durable backoff or a terminal failure. When a grant is revoked, fence future
   actions and cancel pending batch work. A late response can settle an attempt's
   audit status only. It cannot attach summary text or trigger delivery under a new
   grant. Mail already enumerated under a canceled batch is not backfilled.
5. **Notify.** Before Telegram send, recheck the same grant, ensure all selected
   outcomes are terminal and freeze the rendered payload for that send attempt. Keep
   the existing durable send intent and uncertainty handling. Rebuild retry payloads
   from the same outcome set without reclassification. Exclude expired summary text.
   Schedule continued work using the existing occurrence retry transition. An expired
   or superseded occurrence may hand its pending batch to a later eligible occurrence
   under the same grant, without skipping any queued UID or blocking other monitors.
6. **Expire.** Clear summary text in bounded batches through existing worker
   maintenance when it is 30 days old. Exclude expired text at read time even if
   cleanup is delayed. Keep categories, disposition and deduplication keys. Never
   reclassify to replace expired text.

## Approved limits and recovery policy

| Boundary | Limit |
| --- | --- |
| Per scheduled classification batch | At most 5 matching UIDs from the existing discovery window and 5 outcome rows. One message processed at a time per worker claim. |
| IMAP content read | Existing 15-second child ceiling and 128 KiB response ceiling. Request only a bounded subject and up to 16 KiB encoded inline body bytes. Validate literal size and cumulative budget before allocation, and cap content-mode stdout at 24 KiB before buffering. |
| Model input and output | At most 240 subject characters and 4,000 normalized plain-text body characters. Strip recognizable quoted history and signatures where separable. Request at most 256 output tokens and accept one sentence of up to 240 characters for a summary. At most 5 model requests per claim, with 8 seconds per request and 25 seconds total for content processing within the existing 30-second claim. Disable SDK retries. Stop starting work without sufficient remaining budget. |
| Retry | At most 3 known-safe attempts per item in a 10-minute window from its first attempt. Use bounded existing backoff rules and persist readiness. Invalid or refused output and exhausted or permanent failures become unclassified. |
| Uncertain model submission | A timeout or crash after a durable intent is uncertain unless the provider can verify non-acceptance. Hold the attempt from automatic replay and record a safe unclassified reason for operator review. |
| Telegram | One plain-text message per ready batch, rendered within 2,000 characters, with link previews disabled. Reuse the existing Telegram delivery retries and uncertain-send hold. |

An invalid summary with an otherwise valid category leaves the category intact. The
notification counts that item and indicates the summary was withheld. Only the exact
approved content fields may go to the model. Recognizable sensitive values are
excluded or cause abstention. The operator must review provider policy before enabling
the separate worker classifier configuration.

## Constitution Check

| Principles | Design and verification |
| --- | --- |
| I–II | One existing worker and scheduler, one additional work table and a small adapter boundary. No agent framework or model access to tools. |
| III–IV | Map the approved spec to the validation guide. Cover category rules, safe summaries, grants, failure paths and existing count-only regressions. |
| V–VI | Check the grant at each boundary, use least-privilege storage, keep raw content transient and apply application validation independent of the model. |
| VII–VIII | Persist work with cursor advancement, fence side effects and retries, and log categorical events with task, actor and occurrence references. |
| IX–X | Update README, architecture, example configuration and grants in implementation. Verify with CI and require human review. |

Post-design review found no constitution exception. Provider policy approval remains a
deployment prerequisite. The user approved 30-day text retention and bounded model use.

## Project Structure

- `src/eshopi_agent/bot/` owns confirmation and account metadata presentation.
- `src/eshopi_agent/worker/` owns IMAP retrieval, classification and notifications.
- `src/eshopi_agent/shared/` defines durable grants, outcomes and safe shared contracts.
- `alembic/versions/` adds the schema and compatibility constraints.
- `tests/` proves migrations, access, recovery, model validation and privacy boundaries.

See [research](research.md), [data model](data-model.md),
[contracts](contracts/classification.md) and [validation quickstart](quickstart.md).
