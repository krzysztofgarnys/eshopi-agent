# Contract: Recurring Email Monitoring

## Protected account setup

The operator command is `python -m eshopi_agent.worker.email_accounts`.
It provisions nonsecret aliases, IMAP connection metadata, and a reference such as
`SHOP`, or disables and re-enables an account by ID or exact alias. The operator
grants the worker access to a protected secret named `ESHOPI_IMAP_SECRET_SHOP`.
The command never takes a password argument or logs account login names, credentials
or raw provider errors. Only worker instances receive the secret. Rotation for
the same account uses the same reference and a coordinated restart of those workers.
A disabled and re-enabled account requires a fresh confirmed grant before use.
Provisioning rejects a duplicate normalized host, effective port, and exact login
even with a different alias. It also rejects a credential reference already bound to
any other account. Both checks include disabled accounts and cause no IMAP call.
Re-enable the original account to use its existing identity. A different endpoint or
login needs a new account and its own reference. The worker resolves secrets only for
the authorized account. See [account identity and credential ownership](../data-model.md#account-identity-and-credential-ownership).

## Telegram interaction

- “Monitor Shop every 15 minutes” proposes a registered email monitor with an exact
  alias and one of the existing schedule types. Only a provisioned, enabled account
  can be targeted. The model cannot provide the login, host, credentials, or trusted
  destination. Clarify ambiguity before proposing a change.
- Create, pause, resume, and delete use the existing direct reply `/confirm` flow,
  bound to the exact operation, actor, bot, and private chat, with expiration and
  replay protection. Resume summarizes whether progress will continue or a namespace
  reset will establish a new baseline. A reset requires a preview that explicitly
  authorizes skipping existing mail in the observed replacement namespace.
- Listing is read-only. Distinguish saved configuration, authorization, paused state,
  and hold reason. A committed task may be eligible without having executed.
- A notification uses a fixed plain-text layout, such as “Shop: 2 new emails.” The
  alert contains only the approved alias and count and goes to the confirmed
  private destination. Empty or baseline checks send nothing.

## Worker boundaries

The email handler consumes an authorized account ID, mailbox cursor and a time budget.
It receives typed protocol results containing only mailbox namespace, next UID and
UID references. It must not pass a provider session into the scheduler, expose IMAP
data to the model, or fetch material for a hypothetical classifier. A future handler
can reuse the references and add explicitly authorized content retrieval independently
of current scheduling and notification delivery.

| Condition | Result |
| --- | --- |
| First successful check, or explicitly authorized reset | Persist the baseline. No Telegram attempt. |
| Completed UID window, zero selected UIDs | Advance the verified boundary. No Telegram attempt. |
| Completed UID window, at least one selected UID | Commit the scanned boundary and immutable pending batch together. Obtain a separate authorization and send permit. |
| Temporary IMAP failure | Record a safe failed check. Retain the cursor. Retry on the next normally scheduled occurrence. |
| Credential, account, trust or mailbox-identity failure | Deny or hold at the relevant authorization boundary and expose a safe reason. Never advance the cursor. |
| Telegram acknowledgment | Atomically record delivered batch, attempt and occurrence with validated provider reference. |
| Proved temporary Telegram rejection | Use existing retry cadence and deadline with the same batch and fresh authorization. |
| Permanent Telegram rejection or exhausted retries | Close failed with a safe reason and hold the monitor. A confirmed resume allows future batches. |
| Ambiguous Telegram outcome | Verify from available durable evidence. If unresolved, mark review required and prohibit automatic resend. Preserve the old outcome after an authorized resume. |

Use one bounded UID window or an existing pending batch per occurrence. Parent timeout,
socket timeouts, response size limits, and kill/reap of the IMAP child bound provider
work. Fit the read deadline inside the remaining claim budget and fence late results.
Use sanitized subprocess input and output, no shell, and disable raw traffic logging.
