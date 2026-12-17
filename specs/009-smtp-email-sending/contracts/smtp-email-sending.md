# Contracts: SMTP Email Sending

## Telegram tools

| Tool | Input and scope | Response |
|---|---|---|
| `send_email` | Exact sender alias, one to five explicit To addresses and literal subject in the preamble. The bot takes the raw body from the local message after the explicit `Body:` delimiter. | A fully readable, signed preview of From account/address, recipients, subject and body. A direct `/confirm` in the same private chat within five minutes queues one job and returns its UUID after commit verification. |
| `email_delivery_status` | One UUID explicitly present in the current request, as in `Check email delivery status for <job UUID>`. Authenticate the private user. Filter by UUID, original user, chat and bot. | UUID, saved status, relevant timestamps, and a safe reason when applicable. Unknown and out-of-scope references return the same generic response. No confirmation, mutation, payload read or transport call. |

A request can use natural language before the body, while still naming the sender and
recipients and providing a literal subject. For example:

```text
Send an email from shop to buyer@example.test with subject "Shipment update".
Body:
Your parcel will leave tomorrow.
Thank you for your patience.
```

A body delimiter starts a local data block. The bot excludes the block from inference and
preserves whitespace and line breaks apart from transport encoding. The model cannot provide
or edit the body. The application rejects ambiguous or missing fields, duplicate recipients,
non-ASCII envelope addresses, header controls, unsupported forms, and any request that
cannot fit a complete bounded preview. The displayed preview and signed data must match.
Telegram confirmation must identify the original preview from the configured bot and chat.
Confirmations bind the exact current sender, profile and credential revisions. Queueing
does not represent SMTP acceptance.

Status labels include Queued, In progress, Accepted by SMTP server, Failed, Expired,
Authorization changed, and Uncertain — review required. An operator can inspect safe
attempt metadata with the job UUID. An uncertain recipient outcome cannot be resolved
by sending another copy automatically.

## Credential Operator

Proposed commands on the existing `eshopi_agent.worker.email_accounts` CLI:

| Command | Behavior |
|---|---|
| `configure-smtp <alias> --host <host> --port <port> --tls <implicit-tls\|starttls> --from-address <address> --credential-mode <shared\|separate>` | Prepare and validate the sender profile. In shared mode use the authorized existing credential; in separate mode prompt securely. Verify TLS and authentication before activation. Each successful config replacement advances the profile revision. |
| `verify-smtp <alias>` | Verify connection and login over the saved mandatory TLS mode. Send no MAIL, RCPT, or DATA. Report a categorical result. |
| `replace-smtp-password <alias>` | In separate mode, prompt securely and verify SMTP before updating its credential and profile revision. In shared mode, direct the operator to the shared command. |
| `replace-shared-password <alias>` | In shared mode, prompt securely and authenticate against both configured endpoints. After both checks succeed, atomically update both bindings and advance the SMTP profile revision. |
| `disable-smtp <alias>` | Disable SMTP and advance its revision. Existing IMAP settings and progress remain usable. |

The existing IMAP `replace-password` command checks credential mode. For shared accounts
it directs the operator to `replace-shared-password` without modifying credentials. For
separate and IMAP-only accounts it retains its independent replacement behavior. Disabling SMTP does not silently convert shared mode. The operator can
explicitly reconfigure the account to separate credentials. Usernames and passwords are
never command-line arguments, terminal output, or model data.

## Worker to SMTP provider

1. Recheck account, profile, revisions and job scope before providing credentials to SMTP.
   Only an operator-configured authenticated endpoint is allowed. Use a validated SSL context
   with the configured host name. STARTTLS must be offered and succeed, then repeat EHLO.
2. Use the approved From in MAIL and the exact ordered To list in RCPT. Positive RCPT
   replies are 250 or 251. Abort before DATA on any recipient rejection or redirection
   suggestion. No fallback recipients and no convenience send that permits a subset.
3. Before DATA, persist a single fenced permit after another scope and deadline check.
   Send only to the same validated connection with the already approved envelope, and use
   MIME serialization with the exact body and validated headers. Do not retry DATA.
4. Map final 250 to Accepted by SMTP server. Explicit negative SMTP responses are definitive
   rejections. Loss of trustworthy evidence after the permit is uncertain. A later QUIT
   failure does not invalidate a known positive final reply. A Message-ID can help an
   operator investigate but does not authorize or deduplicate transmissions.

[SMTP command replies](https://www.rfc-editor.org/rfc/rfc5321.html#section-4.3.2) ·
[SMTP over TLS](https://www.rfc-editor.org/rfc/rfc8314.html#section-3.3)
