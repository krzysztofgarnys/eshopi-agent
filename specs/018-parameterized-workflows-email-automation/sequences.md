# Critical execution sequences

Each database call below describes a short transaction with its own commit. Network operations take place after the corresponding transaction closes. Dashed returns are observations, never a new grant of authority.

## 1. Parameterized workflow execution

```mermaid
sequenceDiagram
    actor U as Operator
    participant B as Bot
    participant D as PostgreSQL
    participant W as Workflow worker
    participant H as Registered skill
    U->>B: Request revision with assignments
    B->>D: Read stored revision and current domain grants
    B->>B: Resolve defaults and compare literal and parameter limits per purpose
    Note over B,U: Unresolved or unequal limits stop here without a preview
    B-->>U: Signed preview of effective values, targets and effects
    U->>B: Confirm by direct reply
    alt Manual admission
        B->>D: Verify scope and atomically save receipt, run and ordered steps
    else Recurring admission
        B->>D: Reserve original receipt and commit signed task UUID and binding
        U->>B: Second direct reply to the same signed preview
        B->>D: Recover original committed task UUID by receipt
        W->>D: Revalidate approved limits at handoff and admit one pinned run
    end
    loop Each ordered step from the stored revision
        W->>D: Claim descriptor-bounded turn and load prior validated outputs
        W->>H: Resolve registered version and bind inputs
        W->>W: Recheck pinned limits on every turn before protected work
        W->>D: Lock and recheck all inherited read grants, authority and destination at permit
        W->>H: Invoke bounded capability outside write transaction
        H-->>W: Validated result or durable item checkpoint
        W->>D: Checkpoint same step for later claim or advance once on validated success
    end
    U->>B: Inspect run UUID
    B->>D: Read scoped status and safe metrics
```

## 2. Email fetching and classification

```mermaid
sequenceDiagram
    participant W as Worker
    participant D as Domain stores
    participant I as IMAP
    participant A as AI provider
    participant T as Telegram
    W->>D: Check read grant, claim folder epoch and cursor revision
    W->>I: Read bounded UID window and trusted reception metadata
    I-->>W: Namespace, sorted UIDs and coverage
    W->>D: Verify fence and remaining distinct slots then commit frozen members and cursor together
    alt Empty or baseline
        W->>D: Complete typed empty stages with zero sends
    else Selected sources
        loop Bounded ready items
            W->>D: Check source, scope, prompt and classification grant
            W->>I: Read bounded eligible content
            W->>D: Reserve daily unit if capacity remains
            W->>D: Commit and verify intent only with reservation, live claim and time
            alt Authorized and within budget
                W->>A: Submit once inside remaining lease and adapter budget
                A-->>W: Outcome and optional usage
                W->>D: One commit rechecks authority, settles usage and exhaustion, publishes eligible result and bound notice
            else Deferred
                W->>D: Preserve pending source and expose partial counts
            end
        end
        W->>D: Save progress and yield while eligible work remains
        W->>D: On completion publish classified batch once
        opt Bound consumer and eligible attention items
            W->>D: Lock shared attention keys and verify committed group intent
            W->>T: Send bounded private notice
            W->>D: Record acknowledgment or uncertainty
        end
    end
```

## 3. Automatic reply draft preparation

```mermaid
sequenceDiagram
    participant W as Draft workflow worker
    participant D as Reply and source stores
    participant I as IMAP
    participant A as AI provider
    actor U as Operator
    W->>D: Check independent or legacy source, reply AI and manual or schedule consent
    W->>D: Freeze oldest eligible candidates within the independent draft budget
    W->>D: Acquire fenced operation for one item
    W->>I: Read exact namespace and UID
    W->>D: Reserve daily unit under live claim and authority
    W->>D: Commit intent under source, consent, budget, deadline and prompt fences
    alt Verified permit and time available
        W->>A: Submit once after verified commit and time check
        A-->>W: Submission evidence, draft result if valid and optional usage
        W->>D: One commit locks and rechecks authority and case, settles usage and exhaustion, conditionally publishes operation, draft, payload and ready obligation
        alt Publication committed
            D-->>W: Confirm exact revision or verify after lost ACK
            opt Bound ready consumer and current permission
                W->>D: Claim original revision key then commit and verify send intent
                W-->>U: Deliver authorized private draft reference
                W->>D: Settle original group or hold uncertainty
            end
        else Resolved, stale or revoked
            D-->>W: Usage and safe disposition only, previous revision retained
        end
    else No usable permit
        W->>D: Defer safely or reconcile possible submission without replay
    end
    opt Published and still authorized
        U->>D: Review through existing private Bot commands
    end
    Note over U,D: Sending requires separate exact-draft preview and human confirmation
```

## 4. Concurrent allowance reservation

```mermaid
sequenceDiagram
    participant W1 as Worker A
    participant D as Policy, day and attempt store
    participant W2 as Worker B
    participant P as Provider
    W1->>D: Lock guard, policy and UTC day and reserve final unit
    W2->>D: Compete under the same ordered locks for the final unit
    D-->>W1: Reservation committed, held +1
    D-->>W2: No available unit, preserve ready source
    W1->>D: Permit from reserved after current-day checks, totals unchanged
    W1->>P: Submit once after verifying permit, day and time
    alt Confirmed response or authoritative rejection
        W1->>D: Commit observed, held -1 charged +1, first exhaustion and unique notice together
    else Dispatch uncertain
        W1->>D: Commit unknown, held -1 charged +1, first exhaustion and unique notice together
    end
    Note over W1,D: Failure rolls back the full settlement, lost ACK requires fresh verification
    Note over W2,D: Future capacity requires fresh admission and live grants
```

## 5. Worker crash and recovery

```mermaid
sequenceDiagram
    participant X as Original worker
    participant D as Persistence owners
    participant P as Provider
    participant R as Recovery worker
    X->>D: Reserve original attempt
    alt Crash before any durable submission intent
        R->>D: Fence expired claim and release reservation, held -1
        R->>D: Recheck grants and budget for fresh eligible work
    else Intent committed with or without ACK
        opt Original caller verified permit before crash
            X->>P: May submit once before process loss
        end
        R->>D: Claim reconciliation for original dispatch token
        alt Authoritative submission evidence
            R->>D: Observe once, held -1 charged +1 with any first exhaustion and notice
        else Proven non-submission and original sender fenced
            R->>D: Release permit, held -1
        else Cannot distinguish submitted from unsubmitted
            R->>D: Unknown, held -1 charged +1 with any first exhaustion and notice, no replay
            opt Late authoritative response or conclusive proof
                R->>D: Unknown to observed with no delta, or release charged unit on proof
            end
        end
    end
    Note over R,D: Resume unfinished safe members only, no old permit reuse or repeated charge
    Note over R,D: After midnight old permits settle on the original UTC day
```

## 6. Legacy monitoring to workflow migration

```mermaid
sequenceDiagram
    actor U as Operator
    participant B as Bot
    participant D as Folder and task stores
    participant L as Legacy worker
    participant W as Workflow worker
    L->>D: Publish last verified scan and pending UIDs
    U->>B: Confirm legacy pause or removal
    B->>D: Fence writer, preserve pending UIDs and settle or hold shared attention keys before cancellation
    U->>B: Confirm scoped workflow permissions and schedule
    B->>D: Verify old intents and claim folder under new generation
    alt Namespace and handoff evidence agree
        W->>D: Resume pending work and scan from canonical cursor
        L->>D: Late old-epoch write rejected
        U->>B: Later pause workflow and authorize legacy writer
        B->>D: Transfer same folder state after fencing
        L->>D: Resume authorized work from preserved position
    else Namespace or prior effects unresolved
        D-->>B: Safe hold with reset or reconciliation required
        B-->>U: Identify affected mailbox and review state
        opt Verified namespace mismatch
            U->>B: Confirm signed mailbox reset without a monitor
            B->>D: Check authority, observed namespace, revision and epoch then record reset
            W->>D: Authorized writer consumes matching baseline once or holds on further change
        end
    end
```

## 7. Result notification recovery

```mermaid
sequenceDiagram
    participant W as Original worker
    participant D as Result and notice stores
    participant B as Bot schedule store
    participant R as Recovery worker
    participant T as Telegram
    W->>D: Commit result with pending notice only for approved bound consumer
    Note over W,D: Completed classification or draft remains durable after crash
    alt Original generation still authorized
        R->>D: Reconstruct checkpoint without calling AI
        R->>D: Authorized consumer commits verified intent for pending items
        R->>T: Send frozen group once under original permit
        R->>D: Settle delivered, failed or uncertain using original intent
    else Original authority revoked before intent
        B->>D: Revoke or replace the generation
        R->>D: Finalize suppression under bounded recovery
        Note over R,D: New generation cannot adopt suppression or an uncertain send
    end
```
