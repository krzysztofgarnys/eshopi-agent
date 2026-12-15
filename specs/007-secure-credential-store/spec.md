# Feature Specification: Secure Credential Store

**Feature**: 007
**Created**: 2026-12-15
**Status**: Approved and implemented. Local QA passed. Confirmed and pending live checks are recorded in the [quickstart](quickstart.md#manual-smoke-tests).
**Input**: Store complete IMAP account configuration in PostgreSQL, encrypt IMAP passwords with Fernet and an externally held key, and support secure provisioning and password updates.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Provision and update IMAP credentials (Priority: P1)

An operator registers an account and supplies its username and password through a protected
administrative workflow. An authorized worker can use the saved connection settings after
restart. The bot continues to identify the account by alias.

**Why this priority**: The operator needs one durable account record and a controlled way to
change a password.

**Independent Test**: Provision two accounts with different test credentials, restart the
worker, and verify that each worker request uses the correct account. Replace one account's
password and check that its saved monitor and mailbox progress are retained.

**Acceptance Scenarios**:

1. **Given** a valid key and two test accounts, **when** the operator provisions them, **then**
   both complete configurations are saved with their exact usernames in protected
   account fields and their passwords encrypted. Each worker connection uses its own
   account's saved configuration.
2. **Given** an existing account, **when** the operator replaces its password for the same
   endpoint and username, **then** the existing account ID, grants, schedules, and mailbox
   progress are preserved. Changing the endpoint or username still requires a new account
   identity and authorization.
3. **Given** invalid input or a failed save, **when** the operator attempts to provision or
   update an account, **then** a safe error is reported and any previous valid configuration
   remains intact.
4. **Given** an existing account, including a disabled one, **when** a second registration
   uses the same normalized endpoint, effective port and exact username under a different
   alias, **then** the duplicate is rejected. Concurrent submissions for a new identity
   produce one account record.
5. **Given** two updates based on the same saved credential revision, **when** one
   commits, **then** the stale update is rejected and the committed password is preserved.

### User Story 2 - Keep decrypted credentials within the worker boundary (Priority: P1)

The authorized user manages existing monitors in Telegram by alias. The worker retrieves
the matching credentials only after checking the account and authorization.

**Why this priority**: Conversational tools should never handle mailbox sign-in data.

**Independent Test**: Exercise bot lookup, model requests, confirmation and list output,
worker execution, and diagnostic failures with distinct secret sentinels. Check the
bot's deployment permissions and try a deliberately swapped or corrupted credential record.

**Acceptance Scenarios**:

1. **Given** a provisioned account, **when** the bot lists or confirms a monitor, **then** it
   uses only the account data required for task management. The bot and language model
   cannot access IMAP usernames or decrypted passwords.
2. **Given** a missing key, corrupt credential record, disabled account, or mismatched
   account binding, **when** the worker tries to run the monitor, **then** it makes no
   IMAP connection for that attempt and records a safe diagnostic. A bad account record
   leaves other valid accounts usable. A missing or incorrect deployment key blocks all
   credential access for that deployment.
3. **Given** credentials temporarily decrypted for an authorized IMAP connection, **when**
   the attempt completes or fails, **then** no usernames, plaintext passwords, key material, or
   encrypted password payloads appear in chat, model inputs, history, or diagnostics.

### User Story 3 - Migrate existing accounts and recover credentials (Priority: P1)

An operator imports Feature 006 credentials, preserves monitor state, and can restore
access to encrypted records after database loss.

**Why this priority**: Deployments need an upgrade path and a way to recover existing
accounts with the saved credentials and the original deployment key.

**Independent Test**: Interrupt an import of Feature 006 accounts, resume it, then restore
a post-cutover backup with its separately protected key in an isolated environment.

**Acceptance Scenarios**:

1. **Given** Feature 006 accounts and their operator-provided passwords, **when** migration
   completes, **then** the same account IDs, authorization generations, monitors, cursors,
   and delivery history are available. Migrated monitors use the credential store after
   cutover.
2. **Given** an interrupted import or an account with no available password, **when**
   import resumes, **then** existing credentials are preserved, pending accounts retain
   their identity reservation, and pending accounts cannot connect.
3. **Given** a database backup and a copy of its original Fernet key in separately protected
   storage, **when** the operator restores both in isolation, **then** the saved credentials
   can be verified without connecting to IMAP. A missing or incorrect key prevents
   credential use and produce only a safe result.

### Edge Cases

- A saved ciphertext copied to a different account fails account binding checks before
  it can be used for a connection.
- A missing key produces a deployment-level error. An unimported account produces an
  account-level error and can be resolved independently.
- Disabled accounts still reserve their identities so a second alias cannot claim them.
- Pre-cutover backups and logs can contain legacy plaintext account metadata. Handle
  those artifacts as sensitive during retention and recovery.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: Store each IMAP host, port and exact username in protected PostgreSQL
  account fields. Encrypt the password before persistence. Enforce uniqueness on
  normalized host, effective port and exact case-sensitive username across enabled
  and disabled accounts. Preserve the existing alias and authorization rules.
- **FR-002**: Provide a reusable credential-store boundary for authorized encryption,
  storage, decryption, and updates. Bind each encrypted password record to its owning
  integration, account and endpoint so it cannot be substituted across accounts.
- **FR-003**: Keep one deployment Fernet key in protected storage external to
  PostgreSQL. Supply it only to the worker and authorized credential administration.
  Detect a missing or incorrect key before using passwords or writing credentials.
  Back up the key separately from the database, and verify recovery with the
  original key in isolation.
- **FR-004**: Provide protected operator provisioning and password replacement. Receive
  secrets outside Telegram and LLM conversations through a masked prompt or a
  protected input channel. Report success only after durable persistence.
- **FR-005**: Keep usernames and decrypted passwords inaccessible to the bot and
  language model. Limit bot account access to task-management metadata. Authorize the
  worker's exact account request before credential retrieval, and fail closed on missing,
  invalid, or mismatched data.
- **FR-006**: Replace a password atomically under the existing account identity, preserving
  task authorization and mailbox progress. A rejected or stale concurrent update must
  leave the current stored credentials usable.
- **FR-007**: Provide an operator-controlled migration from Feature 006's per-account
  worker secrets. Preserve account IDs, existing authorization, monitor state,
  synchronization cursors and delivery history. After cutover, the active worker
  obtains mailbox credentials from the store. A missing import must surface a safe
  status and prevent a connection for that account. The import must create no new
  plaintext password copies in staging, command output, or diagnostics.
- **FR-008**: Exclude plaintext passwords and key material from database storage.
  Keep usernames, plaintext passwords, key material, and encrypted password payloads
  out of chat, model inputs, history, diagnostics, shell arguments, and source control.
  Record safe results for provisioning, migration, access failures, and password replacement.

### Delivery Constraints

- Use PostgreSQL for persistence and Fernet authenticated encryption for credential payloads.
  Use an established Fernet implementation. [Fernet documentation](https://cryptography.io/en/latest/fernet/)
- Preserve the current bot, worker, and shared boundaries. Reuse existing IMAP
  authorization and read-only monitoring behavior.
- Verify access isolation, password updates, interrupted imports, key recovery, and existing
  monitoring behavior with automated tests.

### Key Entities

- **IMAP account configuration**. Stable account identity, alias, endpoint settings,
  username, authorization state, and associated credential record.
- **Credential record**. Owning integration and account, encrypted password,
  envelope version, and revision needed to protect concurrent updates.
- **External deployment key**. One Fernet key in the operator's protected secret storage.
- **Migration result**. Safe completion status and counts of remaining records,
  with enough information to resume or diagnose a failure.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: Two provisioned accounts resume monitoring after worker restart without
  per-account runtime passwords. Their exact usernames appear only in authorized account
  reads, and the live database contains zero plaintext password sentinels.
- **SC-002**: Across bot lookup, model request, Telegram preview and list, database
  permissions, and diagnostic fixtures, the count of exposed username, password, and
  key sentinels is zero. Swapped, unreadable, and unauthorized records produce zero
  IMAP connections.
- **SC-003**: A post-cutover backup restores in isolation with its original Fernet key.
  Repeat with the key missing and with an incorrect key. Each invalid case
  produces zero successful credential reads, writes, or IMAP connections.
- **SC-004**: An upgrade fixture preserves every existing test account ID, grant,
  monitor, cursor, and delivery record. Each successfully imported monitor runs
  from its saved cursor, and accounts with missing imports make zero IMAP connections.
- **SC-005**: Replacing one account password updates only that account's credentials.
  Its account ID and monitor state are preserved. Rejected or stale concurrent updates
  leave the latest saved configuration usable.

## Assumptions

- The password or app password is the only encrypted account field. The username is
  a protected field and remains case-sensitive. The bot receives alias and task-management
  metadata only. An account ID denotes one immutable endpoint and username.
- An operator-managed secret facility injects the key into the worker and administrative
  processes. The initial release needs no dedicated vault integration or hosted key API.
- Migration is an explicit operator action. Per-account legacy secrets can be supplied
  through a protected channel for import and are removed from the worker environment
  after successful cutover. Key custody and recovery for older backups remain operator
  responsibilities.
- The initial consumer is IMAP. OAuth onboarding, outbound mail, and migration of
  Telegram bot tokens or model API keys are outside this feature.

## Deferred Scope

- Fernet key rotation is deferred to a future feature.
