# Implementation plan — Feature 018

**Branch** `018–Parameterized_Workflows_and_Email_Automation` · **Design review** 2027-01-01  
**Gate** Specification, operator resource policy and refined plan approved for task generation. The [78 tasks](tasks.md) are defined. M5 approved. Final documentation review pending. Implementation and execution verification are pending.

## Summary

Extend the existing owner importer, Telegram confirmation path, PostgreSQL task scheduler and sequential worker. Each run executes its stored revision with its own immutable approval snapshot. Email skills own mailbox and message operations. A mailbox keeps its read position while its authorized writer changes. Each covered AI submission has a durable identity and a place in one operator allowance before it can leave the worker.

All four [reference definitions](examples/) remain independent. They become actual files under `workflows/` during implementation. A fifth file must run on the identical build, with its own sequence and bindings. The [approved contract](contract.md) governs public behavior. The [research decisions](research.md) explain the choice of boundaries.

## Technical context

| Dimension | Design constraint |
| --- | --- |
| Runtime | Existing Python 3.13 application, uv lock, Telegram Bot and background Worker entry points, protected owner CLI. SQLAlchemy 2, psycopg, Alembic, PostgreSQL, PyYAML, Pydantic, tzdata and existing IMAP/OpenAI/Telegram adapters. No new service or dependency. |
| Bounds | Existing YAML byte/depth/node limits, 1–32 sequential steps, 16 KiB validated outputs. Distinct sources per run default to 50 classification, 10 drafts, 20 overdue. Same-purpose selectors share the approved limit. Enforce daily provider allowances separately. Continue across bounded worker turns using descriptor-specific leases and existing content/provider limits. |
| Persistence | PostgreSQL is authoritative for grants, receipts, schedule generations, message identities, eligibility, quota and attempts. Separate provider I/O from transactions. Use database UTC time for admission and recovery; local calendar boundaries only for report windows. |
| Scope | One authorized deployment operator, private actor/chat/bot scope, multiple named accounts, INBOX only. SMTP remains available solely through its existing separate human-approved delivery flow. |
| Verification | Pytest with controlled clocks/providers, two real PostgreSQL connections and runtime roles, actual-file integration, separate manual Telegram evidence. [Validation guide](quickstart.md) |

## Constitution check

| Principles | Entry gate | Design gate |
| --- | --- | --- |
| I, II, IX · simplicity, boundaries, maintenance | Existing capability owners and limits identified. | Extend registered descriptors and repositories. Reuse transports and task execution. Document changes to operator examples, role inventory and recovery guide with the eventual implementation. |
| III, X · specification and human oversight of changes | Approved FR-01–FR-19 and scope recorded. | Task generation is complete. M5 approved. Final documentation review pending. Production changes and merge require their own gates. |
| IV · verification | V1–V19 identify observable outcomes. | Checkpoint, source-removal, quota-race, role and rollback tests have explicit oracles in the validation guide. |
| V, VI · security and user approval | Scoped grants and separate email send confirmation are mandatory. | Bind previews to immutable scope and revalidate at each protected boundary. Use owner-only publication/policy and restricted metadata projections. |
| VII, VIII · durable work and observability | Ambiguous submission requires reconciliation or review. | Persist membership before cursor progress, intent before submission and usage once per attempt. Report partial processing and missing measurements explicitly. |

The original design passed the constitution review. The changes below require human review. Runtime compliance still needs implementation evidence.

## Project structure and component ownership

| Existing boundary | Change and responsibility |
| --- | --- |
| `src/eshopi_agent/workflows/definitions.py`, `skills.py`, `manual.py`, `schedule.py` | Add version dispatch, typed declarations, parameter binding and semantic field kinds. Descriptors declare input safety, target derivation and itemized effect behavior. Strict v1 normalization and existing skill contracts keep their current behavior. |
| `bot/workflows.py`, deterministic command routing, task/confirmation services | Parse assignments without losing duplicates. Produce a reviewed snapshot, create or select task UUID and confirm against the live generation. Add source-scoped resolve/reopen using existing signed mutation receipts. Model tool registration and capability gap detection stay unchanged. |
| `persistence/workflows/{definitions,runs,schedules,execution}.py`, `persistence/tasks/scheduling.py` | Preserve publication, receipt admission, task due slots, one-run-per-occurrence and sequential claim ordering. Extend immutable generations, status projections and item progress checkpoints. Existing reminder cadence/DST behavior stays unchanged. Retire scoped bindings before FK parents. Preserve receipt replay and transitive read authority at permit. |
| `workflows/adapters.py`, `worker/runtime.py`, `workflows/engine.py` | Register nine email capabilities by skill and version. Supply restricted execution context and dispatch any registered handler generically. Reuse `reports.format_counts@1` and `telegram.notify@1`. The engine never selects a business scenario by slug. |
| `persistence/email/monitoring.py`, `classification.py`, `reply_authorization.py`, `reply_execution.py`, `reply_requests.py` | Share cursor and source lookups across legacy and workflow paths, preserve the current transaction owner, prompt pinning and reply publication. Reuse one reply operation for automated generation; exclude workflow-origin operations from independent uncoordinated dispatch. Case commands and worker sends serialize on the same source. Support monitor-independent grants, canonical reset and legacy attention settlement. |
| New capability modules in `persistence/email/` and `worker/` | Folder ownership and scans; source cases, selection and notice evidence; operator allowances and dispatch observations. Keep mapping/query mutation in the owning store and domain rules at the worker/service boundary. Helpers used by an existing transaction take its session. |
| Credentials, providers and prompts | Credential cipher, provisioning, IMAP trust, existing draft renderer, feedback, prompt activation/evaluation and SMTP consent remain authoritative. Extend IMAP metadata retrieval for bounded reception evidence and provider result wrappers for safe submission evidence and numeric usage. Match feedback producers by their pinned authorization origin. No additional inference for reports or authorization. |
| Database and tests | Extend Alembic head 0016 and the deployment role grant/launcher checks in a future implementation. Add actual-file fixtures and failure injection under existing test entry points. Preserve all developer-marked comments and separate mechanical moves from behavior changes. Isolate every disposable schema, runtime pool and role. Benchmark in isolation before enabling AI integration. |

The [data model](data-model.md) defines storage, migration, roles and transaction order. The [workflow interface](contracts/workflow-runtime.md) and [operational interface](contracts/email-operations.md) specify execution, selection and operator controls. Seven [sequence diagrams](sequences.md) trace the critical paths, including result notification recovery.

## Complexity tracking and review risks

| Risk | Mitigation and evidence required |
| --- | --- |
| Old task deletion or overlapping writers loses cursor evidence | One canonical folder row, exclusive owner and per-scan fence. Rehearse handoff in both directions with a gap between writers, ambiguous history and in-flight work (V9/V11). |
| Revocation races with an expensive call or draft publication | Serialize on the actual grant/source, verify intent commit and recheck publication. Already permitted external work settles with original evidence. V4/V6/V10/V12. |
| A stalled or uncertain item blocks an entire mailbox | Durable per-item outcomes and bounded continuation. Transfer outstanding work without delivering another schedule’s batch handle. Respect existing review holds. Exercise limit 1 and multiple workers (V5/V13/V15). |
| Different workers spend the same daily unit | One shared daily accounting boundary for every covered call, durable dispatch key, no refund on ambiguity. Race the final unit and UTC rollover (V14/V15). |
| Reporting claims completeness for history never observed | Store coverage boundaries and gaps; use trusted reception time and frozen windows. Check the two Warsaw DST transitions and delayed occurrences (V8). |
| New generic execution features couple the engine to email | Keep email-specific authorization, semantic kind names, quota, candidate ordering and reports in registered capabilities. Execute reordered fifth file and unrelated typed fixture (V3/V16). |

The two largest changes are separating mailbox progress from task lifetime and extending dispatch fencing to individual AI calls. Both follow directly from the accepted recovery and cost requirements. No constitution exception is requested.

## Focused architecture review

| Finding | Refined design and evidence |
| --- | --- |
| Pending result notification | Record the obligation with the committed result under the original approved consumer. Keep it in the existing proposed item fence. Revocation suppresses unsent work, preserves evidence and leaves the business result intact. No implicit delivery from YAML without a bound notice step. V18. |
| Creation replay | Bind the proposed task UUID to the signed original request. Claim the existing unique receipt before any mutation. Concurrent confirmations recover one committed UUID. A new original request can create an independent instance where allowed. V4. |
| Allowance settlement | Use attempt states as the accounting source. Reconcile under the original day lock. A lost permitted dispatch is charged once, late observation adds no unit, and only fenced proof can release an original charge. V14, V15, V19. |
| Manual verification | Try conflicts with a live legacy writer and with a scheduled writer between occurrences. Pause and verify ownership release before a successful manual run. Exercise UIDVALIDITY on a dedicated final fixture. V4, V9. |
| Persistence complexity | Reuse the current receipt, case/draft, task and recovery infrastructure. Keep domain notice rights, effect evidence and source identity explicit. Derive quota totals from attempts. The trade-offs are recorded in [research](research.md#refinement-trade-offs). |

## Analysis remediation

The following matrix tracks the 20 findings against the approved design. **Addressed** and **Resolved** mean the contracts and planned verification now describe the correction. All implementation and runtime evidence remains pending. Task IDs refer to [tasks.md](tasks.md). Each row also updates that task set. The artifact column identifies the principal supporting revisions.

[Spec](spec.md) · [Public](contract.md) · [Model](data-model.md) · [Runtime](contracts/workflow-runtime.md) · [Mail](contracts/email-operations.md) · [Sequences](sequences.md) · [Verification](verification.md) · [Guide](quickstart.md) · [Baseline](baseline.md) · [Research](research.md) · [Checklist](checklists/requirements.md)

| Finding | Original severity | Applied correction | Modified artifacts | Affected tasks | Remaining risk or evidence | Status |
| --- | --- | --- | --- | --- | --- | --- |
| H1 | HIGH | Swap the classification PK only after a one-to-one backfill. Convert legacy ORM lookups and retain tuple uniqueness. | Baseline, Model, Research, Verification | T003, T006, T009–T011, T037, T044 | Rehearse conflicts, pending claims and downgrade refusal on populated 0016. | Addressed |
| H8 | HIGH | Define canonical columns and constraints with exact task citations, typed FKs, optional origins and partial uniqueness. | Model, Verification | T003–T011 | Validate actual constraints, access paths and runtime grants. | Addressed |
| H9 | HIGH | Share attention keys and group settlement across writers. Transfer pending work before cancellation and fence missing historical evidence. | Spec, Public, Model, Mail, Sequences, Verification | T010, T025–T030, T040, T043–T044, T069, T072 | Erased historical membership may require review. | Addressed |
| P3 | HIGH | Isolate schema, roles, connection options, advisory keys and migrations. Give public-only checks and measurements dedicated databases. | Baseline, Guide, Verification | T001–T004, T011, T038, T074 | Requires disposable PostgreSQL resources and real restricted roles. | Addressed |
| M1 | MEDIUM | Specify legacy account-before-occurrence and workflow occurrence-before-binding paths, ordered shared locks and separate claim transactions. | Model, Verification, Baseline | T023, T025–T029, T032–T034, T043, T072 | Race opposite acquisition paths under load. | Addressed |
| H2 | HIGH | Enroll, resolve and revoke explicit mailbox permissions and reply-AI access without a legacy task. Pin one authorization origin. | Spec, Mail, Guide, Verification, Baseline | T025, T027, T047, T050, T055 | Verify ambiguous origins, stale references and revocation without fallback. | Addressed |
| H3 | HIGH | Confirm one canonical reset with pinned namespace, revision and epoch independent of monitor lifetime. | Spec, Public, Mail, Model, Sequences, Guide, Verification | T026–T030, T077 | A missing chain or second mismatch remains held. | Addressed |
| H4 | HIGH | Recheck case and grants in the usage and conditional publication transaction. Publish operation, payload, draft and ready obligation together. | Spec, Model, Mail, Sequences, Verification | T037, T044, T052–T054, T072 | Test both lock winners and ambiguous commit. | Addressed |
| M2 | MEDIUM | Distinguish pause, resume, replacement and scoped retirement. Unbind before task deletion and replay only authenticated historical receipts. | Spec, Public, Runtime, Model, Verification | T020–T025, T028–T030 | Confirm FK behavior and prevent recreation after retirement. | Addressed |
| M3 | MEDIUM | Pin contributing read permissions through pure formatting and enforce them at the generic external permit. | Spec, Public, Runtime, Model, Sequences, Verification | T014, T017, T019, T063, T067, T071 | Revoke between calculation and send, including retries. | Addressed |
| M4 | MEDIUM | Preserve prompt-improvement evidence by exact authorized producer, revision and non-null origin. | Spec, Mail, Research, Baseline, Verification | T027, T052, T055, T074 | Check both origins and revoked evidence. | Addressed |
| H5 | HIGH | Couple charging, first exhaustion and unique private notification in one commit, including recovery and zero-limit denial. | Spec, Public, Model, Mail, Sequences, Verification | T008, T031–T036, T072 | Verify joint rollback, late settlement and Bot readiness with replies disabled. | Addressed |
| H6 | HIGH | Classify submission evidence independently of output validity. Charge rejections and uncertain calls once. | Baseline, Public, Model, Mail, Verification | T031–T037, T044, T054 | Transport ambiguity requires a hold without automatic replay. | Addressed |
| H7 | HIGH | Bound generic turns by descriptor, parent and item deadlines. Continue from durable outcomes and reconcile child intents. | Spec, Runtime, Model, Research, Sequences, Verification | T014, T019, T037, T041–T044, T054, T072 | Validate slow I/O, progress, expiry and cancellation with controlled clocks. | Addressed |
| P1 | MEDIUM | Require T038 and measurement review before operational classification or automated draft integration. | Guide, Verification | T037–T038, T044, T046, T054, T057, T074 | Review contention and query plans on representative data. | Addressed |
| M6 | MEDIUM | Prove accounting with seeded operations in Phase 6. Complete mixed V14/V15 after real-file registration. | Guide, Verification | T031–T038, T070, T072, T074 | Fixtures cannot establish whole-workflow behavior. | Addressed |
| P2 | MEDIUM | T040 uses seeded publication records. Exercise real producers in their own phases and together in T072. | Verification, Guide | T040, T043–T046, T052, T054, T057, T072 | Compare fixtures to real publication and recovery. | Addressed |
| M5 | MEDIUM | Share one distinct-source limit per run and purpose. Reject provably incompatible definitions and unequal effective limits before preview. Revalidate on execution and recover frozen membership. | Spec, Public, Model, Runtime, Mail, Sequences, Research, Verification, Guide, Checklist | T007, T012–T019, T020–T024, T039–T042, T051–T053, T058–T062, T070, T072 | Verify overlapping batches, restart and independent purposes against PostgreSQL. | Resolved |
| L1 | LOW | Align approved design and task status, pending remediation review and unexecuted evidence. | Spec, Public, Plan, Checklist, Guide, Verification | T074–T078 | Keep 017 deferred results separate. | Addressed |
| L2 | LOW | Trace delivery and documentation to FR-13, V11 and SC-06. Link all success criteria to planned evidence. | Checklist, Verification, Plan | T074–T078 | Actual evidence must be recorded before closing tasks. | Addressed |

**M5 approved by human review.** The [selection contract](contract.md#candidate-selection-and-progress) applies one shared limit per purpose after resolving defaults. A conflicting run or schedule configuration receives no confirmation preview. The four reference definitions retain their existing bounds. The fifth reporting composition has no bounded selector.
