# Planning Decisions: AI Email Classification

## Grant and pending work

**Decision.** Add a classification-specific action to the existing monitor grant.
Use the normal confirmed Telegram mutation flow for activation and for switching
back to count-only. Reuse the current monitor identity, mailbox cursor, worker claim
and Telegram send-intent flow. Stamp classification batches with their issuing grant.
Persist selected UID rows in the same transaction that advances the cursor.

**Why.** Existing count-only permissions must stay limited. A mode hidden in a
worker configuration flag would broaden existing grants. The present batch already
contains pending UIDs, so a separate broker, worker fleet, or scheduler adds no value.

**Alternative.** A second recurring task for the same inbox introduces a second
cursor and contention over the existing one-active-monitor rule. Reconsider only
if workloads outgrow the bounded scheduled handler.

## Content and provider boundary

**Decision.** Keep UID discovery unchanged for count-only monitors. Add an exact-UID
content operation to the existing bounded IMAP subprocess. Verify UIDVALIDITY, use
read-only section fetches, limit MIME metadata and response literals, and decode only
an eligible inline text/plain leaf. Skip unsupported or unsafe content.
[IMAP FETCH and BODY.PEEK](https://www.rfc-editor.org/rfc/rfc9051.html#section-6.4.5)

Use the existing OpenAI client conventions in a separate worker classifier adapter.
Send a strict structured output request with no tools or conversation history.
Validate category and summary again in application code. Set `store=False`.
The operator must review the applicable provider data controls and approve the
deployment configuration before enabling classification. The storage setting alone
does not exclude provider abuse-monitoring retention.
[Structured Outputs](https://developers.openai.com/api/docs/guides/structured-outputs) ·
[Provider data controls](https://developers.openai.com/api/docs/guides/your-data)

**Alternative.** Fetching whole MIME messages expands data exposure and makes a small
text limit ineffective against large attachments. Tool calling would grant an
unnecessary control path, and parsing free-form output makes schema failure harder
to distinguish from uncertainty.

## Notifications and retention

**Decision.** Reuse the existing Telegram transport. Render a fixed count header and
bounded, labelled AI paraphrases for the two eligible categories. Enforce a single
message size budget. Store only accepted paraphrases and expire their text after 30
days in the active database. Keep classification and deduplication metadata under the
operational history policy. Document the independent handling of database backups,
provider retention and Telegram copies.
[Telegram sendMessage](https://core.telegram.org/bots/api#sendmessage)

**Why.** The user asked for actionable context. A short paraphrase can still be
sensitive or inaccurate. Filtering known patterns and copied text reduces risk, but
cannot reliably identify every sensitive value or factual error. Withhold questionable
text and keep the category when valid.

**Alternative.** Sending full subjects or excerpts would expose raw mail fields.
Splitting a batch into several Telegram sends would add partial delivery and replay
cases, so bound the batch instead.
