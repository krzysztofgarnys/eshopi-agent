# Contracts: AI Email Classification

## Confirmed monitor controls

- Proposed Telegram request **Enable AI classification for shop** selects one existing
  monitor by its exact alias. The preview names the account, INBOX, external model
  processing of bounded subject and plain-text body text, the eligible summary
  categories and the current private chat. A direct reply with `/confirm` binds to the
  preview, current monitor and grant. Ambiguous selections require clarification.
- Proposed request **Disable AI classification for shop** previews a return to
  count-only alerts with the current schedule and private destination. Confirmation
  supersedes the classification grant and stops new classification side effects.
  A user can pause or delete the monitor through existing controls.
- A paused monitor resumes under a confirmed count-only grant. Enabling classification
  again requires a distinct confirmation. Restart alone does not change permissions.
- An active grant never authorizes other folders, accounts, destinations or actions.
  Recheck authorization before each IMAP content read, model submission and send.
  Missing worker configuration surfaces a safe unavailable status without external
  classification calls. Revocation controls remain available while disabled.

## Model input and output

- The worker sends a fixed instruction to classify the message and generate a
  descriptive paraphrase where eligible. The message's bounded subject and
  plain-text body are passed as untrusted data. Do not send the alias, account login,
  credentials, chat ID, sender fields, attachments or conversation history.
- Use strict structured output with required fields `category` and `summary`,
  no extra properties, no tools, and no response chaining. Apply the approved
  [content and request limits](../plan.md#approved-limits-and-recovery-policy).
- `category` uses `important`, `requires_response`, `informational`, `spam`,
  or `unclassified`. `summary` is a string or null. Information, spam and
  unclassified outputs never use a summary. Local abstention reasons are separate
  from model output.
- Apply independent local validation. Eligible text must be a short plain-text
  paraphrase. Withhold recognizably copied subject or body excerpts, credential and
  contact patterns, links, mentions, instructions presented as actions, control
  characters, and unsafe or oversized text. Retain a valid category when summary
  validation fails. Invalid category, refusal or incomplete output is unclassified.
- Never send raw content or raw model output to Telegram or store it locally. Accepted
  summary text is still treated as untrusted and sensitive.

## Example notification

```text
shop: 4 classified
Important 1 | Requires response 1 | Informational 1 | Spam 1 | Unclassified 0

Important (AI summary): A supplier reports a delay to this week's shipment.
Requires response (AI summary): A customer asks whether Friday delivery is possible.
```

Use application-authored labels and counts. List only validated and unexpired
summaries. If one is absent, indicate the number withheld without echoing the
content or failure details. The current grant supplies the private destination.
