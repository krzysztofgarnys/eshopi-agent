# Validation: AI Email Classification

Use synthetic mailboxes, a private Telegram test bot, and a disposable PostgreSQL
instance. Live checks and the authorized live model pilot are pending.

## Setup

Follow the [credential store quickstart](../007-secure-credential-store/quickstart.md)
for Docker, database roles, the external Fernet key and two test accounts.

```powershell
uv sync --locked
uv run --locked alembic upgrade head
uv run --locked alembic current
```

Expect `0006_email_classification (head)`. In the administrative `psql` session
for the same database, apply or reapply the role grants from the repository root.

```text
\i docs/credential-store-grants.sql
```

Use separate bot and worker terminals. Keep the existing Telegram identity,
role-specific database URLs and bot conversation settings. The
`ESHOPI_EMAIL_CLASSIFICATION_ENABLED=true` setting opts the deployment into Feature
008 and is set for both processes. Inject the separately scoped
`ESHOPI_EMAIL_CLASSIFICATION_API_KEY` and `ESHOPI_EMAIL_CLASSIFICATION_MODEL` only
into the worker through protected settings. Review provider data controls using a test
project before enabling outside content processing. The bot retains its existing LLM
settings for interpreting commands.

```powershell
# Bot terminal
uv run --locked python -m eshopi_agent.bot

# Worker terminal
uv run --locked python -m eshopi_agent.worker
```

## Acceptance walkthrough

1. **Isolation.** Establish baselines for shop and support. In the private Telegram
   chat, request `Enable AI classification for shop`. Confirm the exact preview
   with `/confirm`. Verify support remains count-only.
2. **Classification and summaries.** Send four synthetic shop messages with clear
   categories. Expect one count in each category after processing, with one AI-labelled
   summary each for Important and Requires response. Informational and Spam contribute
   counts only. Inspect the disposable database as an authorized test administrator
   and verify stored categories and allowed summaries, worker-only privileges, and
   no raw subject, body, attachment or model response fields in Feature 008 records.
3. **Input and output safeguards.** Use mock fixtures for malformed MIME, oversize
   literals, stale namespace, requests embedded in email, malicious model output, and
   invalid summary text. Verify no unauthorized action or content disclosure. Verify a
   valid category survives a withheld summary.
4. **Recovery and scope.** Restart the worker with work partially complete. Verify
   the same durable outcomes are reused. Simulate unknown model acceptance and
   Telegram delivery with mocks. Verify neither operation is automatically repeated.
   Pause, delete or disable a classified monitor and confirm pending work cannot send
   under a new grant. Confirm ordinary count-only monitors still work.
5. **Retention.** In a fixture with expired summary text, run worker cleanup. Verify
   text is cleared in bounded batches while outcome and deduplication metadata remain.
6. **Pilot evaluation.** Review the labels for 16 synthetic clear messages, four
   per category. Pass the proposed target with at least three correct in each category.
   Review the two eligible summary types for factual accuracy, brevity and privacy.
   Use separate ambiguous and adversarial examples to test abstention.

Run the [locked QA harness](../../README.md#development-setup) and
[PostgreSQL integration suite](../../README.md#run-postgresql-integration-tests).
Record fixture-based evidence separately from the authorized live pilot and smoke test.

## Verification record

| Check | Result |
| --- | --- |
| Locked environment, Python pin, Ruff lint and format, and mypy | Passed locally |
| Default pytest suite | 176 passed |
| PostgreSQL integration suite | 37 passed on disposable PostgreSQL 18 |
| Live IMAP and Telegram smoke test | Pending |
| Configured-model pilot on the labelled fixture set | Pending |

Automated regressions exercise the five-message batch cap, the remaining claim budget,
reclaiming unprocessed UIDs, expired summaries, and denied or uncertain submissions.
For operational investigation, inspect only classification category, safe reason, status
and expiry metadata. Avoid copying message content or summary text into logs or tickets.

The worker processes eligible inline plain text. Unsupported or unsafe formats can
produce unclassified results. A model-generated summary can be inaccurate, so the
Telegram alert labels it as AI-generated. The provider, Telegram and database backups
have retention policies independent of the application's 30-day summary expiry.
