# Data Model: AI Email Classification

## Existing records

| Canonical field | Feature 008 rule |
| --- | --- |
| `reminder_delivery_grants.action` | Add `email_classify_notify` for explicitly confirmed triage. The existing `email_read_notify` action remains count-only. Classification uses the existing actor, bot, chat, task, account and account generation scope. |
| `mail_notification_batches.classification_grant_id` | Nullable UUID. Present only for classification batches. Capture the original grant ID. Treat it as a historical identifier, because replacing a grant changes its ID and deleting it must preserve delivery history. |

Batch creation remains atomic with mailbox cursor advancement. Existing
`mail_notification_batches.pending_uids` continues to organize selected work until
delivery settles. The existing one-active-batch-per-monitor constraint applies to
both modes. Store no raw content or rendered message body in either mode.

## Classification work and outcome

Use one `email_classifications` row per selected mailbox message. The current feature
supports INBOX only, so the mailbox is fixed in the contract and part of the scope,
with no separate configurable mailbox field.

| Canonical fields | Invariant |
| --- | --- |
| `email_classifications.task_id`, `email_classifications.account_id`, `email_classifications.uidvalidity`, `email_classifications.uid` | Required composite identity and unique key. Namespace and UID are positive IMAP identifiers. Retain the task ID for history after deletion. |
| `email_classifications.batch_id` | Required reference to the originating mail batch and its grant. Establish it with the work row before advancing the cursor. The batch cannot be replaced by a newly approved grant. |
| `email_classifications.status`, `email_classifications.category`, `email_classifications.reason` | Work status is pending, submitting, classified, unclassified or canceled. Only classified rows carry one of the four categories. Use a categorical reason for failure, uncertainty or withheld summary. |
| `email_classifications.summary`, `email_classifications.summary_expires_at` | Nullable stored paraphrase and expiry. Present together only for classified Important or Requires response. Limit text to 240 characters. Clear both when expired and record the expired disposition. |
| `email_classifications.attempt_count`, `email_classifications.first_attempt_at`, `email_classifications.ready_at`, `email_classifications.attempt_token` | Durable attempt budget and next eligibility. Fence outbound submissions and result writes with the token and current scheduler claim. Record model intent before sending. |
| `email_classifications.finished_at` | Required for terminal rows. The batch links the outcome to the original run. |

## State transitions and visibility

- Pending items may enter submitting after an authorized content read. Known-safe
  transient failure may return work to pending within the attempt and time limits.
  An ambiguous submission reaches terminal unclassified with a review reason.
- Successful model output finishes the row. A valid category may finish with
  withheld summary text. Invalid category data finishes as unclassified.
- A canceled batch makes all unsettled rows ineligible. Settle them as canceled using
  the worker lifecycle without giving the bot access to classification data. Completed
  rows stay available as history and cannot be sent under a replacement grant.
- A batch can acquire a Telegram send intent only when its pending items are settled
  and its original classification grant remains active. Existing occurrence and
  execution attempt rows remain authoritative for Telegram delivery status.
- The worker role may read and write classification rows and expire text. Bot and
  credential-operator roles cannot read outcome or summary rows. Avoid raw content,
  summary text, and provider payloads in operational history and diagnostics. Limit
  access to summaries in backups. Expiry in the live database does not erase backups
  or delivered Telegram copies.
