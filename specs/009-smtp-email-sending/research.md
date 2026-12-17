# Research and design decisions

## Reuse the infrastructure around a dedicated one-time job

**Decision.** Use the existing tool registry, signed confirmation, mutation receipts,
PostgreSQL connection/pool, bounded claim patterns, Worker loop, and credential verifier.
Represent SMTP as an approved one-time job, with a small submission service independent of
the recurring handler registry.

**Why.** The current occurrence schema models a recurring authorization and a scheduled
slot. SMTP requires one approval for one immutable envelope and payload, plus different
protocol checkpoints. The worker can share recovery and fencing principles without
changing reminder or IMAP behavior. [Architecture](../../docs/architecture.md)

**Alternative.** Add a one-time recurrence and reuse recurring grants. This would give
the workflow a recurrence or reusable authority that the user never approved. A separate
service or broker would duplicate the current persistence and worker infrastructure.

## Share credential material without sharing its binding

**Decision.** Keep one credential row per integration and account using `imap` and `smtp`
bindings. Shared mode authorizes the same secret at both operator-verified endpoints and
stores two independently bound envelopes. Separate mode rotates SMTP independently.

**Why.** The existing envelope binds protocol, account UUID, host, port and revision.
An SMTP reader cannot use an IMAP envelope. Endpoint change verifies the original binding,
then stores a newly bound envelope under the new revision. Shared updates commit both
rows and the SMTP profile revision atomically after verification. Password-only updates
preserve the existing IMAP account generation and cursor.
[Credential binding](../../src/eshopi_agent/worker/credential_crypto.py)

**Alternative.** Reference or decrypt the IMAP envelope directly in SMTP. This weakens
the password's binding to the authorized use and endpoint.

## Preserve exact user content and keep the status response minimal

**Decision.** Use an explicit body delimiter with a locally extracted verbatim body. Send
only the metadata preamble to the model. For lookup require the exact displayed job ID
and return application-rendered metadata from a scoped query. Restrict addresses to plain
ASCII mailboxes for the first release. Encode Unicode subject and body through MIME.

**Why.** A model cannot reliably attest that body text is unchanged. A visible complete
preview and deterministic extraction preserve the approval boundary. Status needs no
content-bearing model response or extra confirmation. Preview signatures cover the
displayed representation as well as approved fields.

**Alternative.** Let the model generate or reconstruct message text. This would extend
the feature into composition and could change what the user intended to authorize.

## Require all recipients before granting DATA

**Decision.** Use standard-library SMTP with a verified SSL context. After mandatory
STARTTLS, repeat EHLO before authenticating. Use explicit MAIL, RCPT and DATA operations.
Send DATA only after positive RCPT replies for all approved recipients and a committed
SMTP permit. Treat final 250 as SMTP acceptance, clear final 4xx/5xx as rejection,
and unverifiable acceptance as uncertain. Never send again after an uncertain result.
[Python SMTP client](https://docs.python.org/3.13/library/smtplib.html#smtplib.SMTP.sendmail) ·
[SMTP protocol sequence](https://www.rfc-editor.org/rfc/rfc5321.html#section-4.3.2) ·
[Submission TLS modes](https://www.rfc-editor.org/rfc/rfc8314.html#section-3.3)

**Why.** The standard convenience send can transmit to accepted recipients when another
recipient was rejected. A lost final acknowledgement can happen after server acceptance.
A Message-ID aids investigation and supplies no SMTP idempotency guarantee.

**Alternative.** Repeat on network timeout or rely on provider-specific Sent folders.
Neither can verify that the exact job is safe to repeat across the supported providers.

## Bound I/O without depending on Python thread cancellation

**Decision.** Adapt the existing isolated, bounded IMAP subprocess pattern to SMTP. Use
a small bounded pipe protocol. The child reaches the verified recipient gate, reports
readiness, and waits for one parent signal before DATA. It never uses database credentials.
The parent owns all database work, and timeout or cancellation kills and waits for the child.

**Why.** A timed-out synchronous call in a background thread could continue after the
worker considers it stopped. A one-way decision after a durable permit fences this fault.
A provider can still accept data already sent, so a stopped process does not turn an
uncertain result into a known failure. [IMAP subprocess pattern](../../src/eshopi_agent/worker/email_imap.py)

**Alternative.** Hold locks during the external call. This would block concurrent
operations during network delays and cannot atomically commit with a remote server.
