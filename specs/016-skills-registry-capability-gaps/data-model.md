# Feature 016 Data Model and Transaction Boundaries

## Code-defined capability

| Field | Rule |
| --- | --- |
| Capability ID | Stable in code. Use existing identifiers or a reviewed stable grouping. |
| Label | Reviewed, user-facing description. Keep model instructions out of Telegram output. |
| Workflow references | Existing tool, literal command, conversational action or shared scheduled task kind. |
| Configuration and approval | Existing applicability rules and approval requirements. Authorization remains request-specific. |

This projection has no PostgreSQL table. A transient request disposition also has no table.

## Capability gap observation

Migration 0014 created `capability_gap_observations`. Migration `0015_semantic_gap_categories` preserves its rows and adds the nullable scoped `candidate_id` reference.

| Field | Rule |
| --- | --- |
| `actor_id`, `chat_id`, `bot_id` | Positive PostgreSQL bigints from the verified private Telegram scope. |
| `request_digest` | Digest of the original validated `Origin.delivery_key`. The unique request identity is the full scope plus this digest. |
| `capability_id` | Validated lowercase ASCII identifier, at most 64 characters. Use namespaced IDs such as `email.auto_reply`. Resolve reviewed equivalents to the same ID before insert. |
| `capability_description` | Canonical code-defined display text, at most 120 characters. Validate it against the known labels or the label derived from the allowed generic terms before writing. Arbitrary user or model text is invalid as either field. |
| `recorded_at` | PostgreSQL time with timezone, using the existing database clock convention. |

The scope and request digest form the primary key. Reprocessing the same update is a no-op even if the classifier or vocabulary changes. A different request creates a distinct observation. Gap rows contain no raw message, email content, private identifiers beyond the authorized scope, addresses, secrets, or provider diagnostics.

## Semantic extension

Migration 0015 adds a nullable scoped candidate reference and the `capability_gap_categories` table keyed by actor, chat, bot and normalized ID. A candidate and its first observation commit together after authenticated Telegram confirmation. The signed preview is carried by Telegram and has no database row. Existing reviewed observations retain their original identities. The Bot may insert identity columns only on the category table. The owner locks a pending category to approve, merge into a final approved identity or reject. The final state, canonical target, database reviewer and timestamp are durable. A grouped read joins approved mappings and includes legacy reviewed rows. Pending and rejected observations remain private to review.

## Original writes and reads (0014 baseline)

- The Bot verifies ingress and origin, selects an affirmative safe gap candidate and validates its canonical identifier and description. Only then does the capability gap store open a new short transaction.
- Insert with conflict handling on the scope and request digest. Confirm success only when the transaction succeeds. A duplicate leaves counts unchanged. A lost or ambiguous acknowledgment yields an unverified-save result. Redelivery remains safe under the unique key.
- The scoped report groups by `capability_id` and counts observation rows. Sort by count descending and ID ascending. Render reviewed labels for the grouped IDs, including historical IDs retained in the vocabulary. If a group cannot be safely labeled, show a generic unavailable label with its count. No stored text is sent directly to Telegram.
- Reports do not mutate history. Individual observations remain available across restarts. This plan adds no automatic retention, deletion or promotion rule.
- The migration registers the mapping with the existing metadata. Grant the existing Bot runtime role only `SELECT` and `INSERT`; keep PUBLIC, Worker and other runtime roles without feature access. As with existing Bot stores, enforce actor/chat/bot isolation through explicit query predicates. Exercise it with cross-scope fixtures. Leave existing table grants and transaction owners intact. No provider or Telegram network call runs inside the observation transaction.
