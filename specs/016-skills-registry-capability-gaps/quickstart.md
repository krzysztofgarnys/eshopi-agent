# Feature 016 Validation Quickstart

Run after implementation and human approval. The scenarios below are planned acceptance checks.

## Set up

Use the [local locked toolchain](../../README.md#development-setup) and [disposable PostgreSQL tests](../../README.md#run-postgresql-integration-tests). For manual checks, use existing protected launch profiles, an authorized private Telegram chat and synthetic mail. Configure one supported action and leave a different implemented capability disabled. Do not copy real request text or credentials into test artifacts.

After applying the feature migration to the disposable environment, start the Bot in its existing task mode. Start the Worker only for existing workflow checks that need execution. Use the [Telegram contract](contracts/telegram-capabilities.md).

## Validate

| Spec coverage | Exercise | Expected result |
| --- | --- | --- |
| FR-001–004, SC-001–002 | Send `/skills`; ask to list tasks; request a known disabled action; try a known action with a missing grant, expired confirmation or ambiguous target. | The catalog contains existing actions, including a disabled implemented action. The existing handlers and approval path remain responsible for supported work. The blocked requests create no gap. |
| FR-004–005, SC-002 | Simulate provider timeout, no tool proposal, malformed proposal, SMTP uncertainty and an unrecognized or mixed unsupported request. | Existing error or clarification behavior. No observation is written, including for previously unknown capability categories. |
| FR-005–006, SC-003 | Send `Enable automatic replies to incoming email` in the authorized chat. Replay the same message using the Bot test harness. Submit a second distinct request with a reviewed equivalent phrase. Restart the Bot. | Two observations for the two distinct requests, one grouped row with count two after restart, and zero external effects. A duplicated or concurrently processed request adds no row. |
| FR-006, FR-008, SC-003–004 | Request `/gaps` before recording a gap, after recording one, and with an unavailable store. Simulate an ambiguous write acknowledgment. | Empty, populated and unavailable reports are distinct. Verify that neither `/skills` nor `/gaps` calls the LLM, with and without a configured provider. An unverified save is not claimed as successful. A retry stays idempotent. |
| FR-007–009, SC-004–005 | Use fixture mismatches for actor/chat/bot and forwarded messages. Attempt to insert candidate labels with an address, secret, unreviewed alias or raw request text. Use restricted database roles to verify permissions. | No cross-scope disclosure or insertion. Unsafe candidate data is rejected. Bot has scoped application access and only read/insert grants. Worker and PUBLIC have no new privileges. No runtime registry changes or permission escalation occur. |

Check the new behavior with mocked Telegram and provider responses first. Reuse existing regression tests for exact confirmations, numbered task selection, callback identity, feedback-comment routing, feature flags, receipt replay, SMTP fencing, and standalone Bot and Worker imports. Review changes in files with `# ##` comments against their original wording and context.

Run the full QA sequence in the [README](../../README.md#development-setup), including the marked PostgreSQL suite in a disposable database. Confirm fresh and existing-schema migration coverage and role permissions. Report manual and automated results separately.
