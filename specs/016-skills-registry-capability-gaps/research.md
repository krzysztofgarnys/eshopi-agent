# Feature 016 Design Decisions

## Keep one source for implemented actions

**Decision** - Derive an implemented capability from the tool or workflow declaration that already defines it. Attach human-readable display metadata beside a declaration when its current description is unsuitable for Telegram. Project availability using the existing configuration checks.

**Rationale** - [`task_tools.registry`](../../src/eshopi_agent/bot/task_tools.py) assembles the tool entries. [`ToolExecutor.definitions`](../../src/eshopi_agent/bot/tools.py) exposes only enabled callable definitions to the model. A separate catalog built from these filtered definitions would mistake disabled actions for missing capabilities. The registry projection should see the declaration before filtering. The [literal reply command list](../../src/eshopi_agent/bot/email_reply_commands.py) and [conversational grammar](../../src/eshopi_agent/bot/conversational_email_replies.py) already describe their respective routes. Worker handlers use shared task kinds, so the Bot need not import Worker.

**Alternatives considered** - A database registry or separate global list would create another source of truth. Registering disabled actions with the executor would change what the model can propose. Both are unnecessary.

## Original decision on affirmative evidence

The approved semantic extension supersedes this baseline decision. See the [implementation plan](plan.md#implemented-semantic-extension) for the function-calling, safe discovery and review boundaries.

**Decision** - Detect gaps only for clear operational requests that match a small human-reviewed vocabulary of unsupported actions. Match complete, unambiguous forms or reviewed aliases, such as a request to enable automatic email replies. Treat drafting, confirming a send, the supported workflow with blocked prerequisites, mixed requests and hypothetical questions as separate cases. Validate the candidate against the implemented capability projection before treating it as missing.

**Rationale** - [`TaskManagement.propose`](../../src/eshopi_agent/bot/task_management.py) uses a missing proposal for clarification and existing failure outcomes for timeouts or invalid responses. Neither proves unsupported functionality. A local affirmative recognizer handles the MVP exercise without expanding provider processing. Generate labels from reviewed descriptions and validate the identifier/description pair before persistence. Unknown or unsafe variants fall back to clarification or the current response. This deliberately favors fewer false gaps. Extend the vocabulary through human-reviewed code changes.

**Alternatives considered** - Treating every no-tool result as a gap would turn failures and ambiguity into misleading records. Persisting a model-generated slug or paraphrase would risk retaining identifying material and splitting equivalent requests. A second general model classifier would add latency and privacy review.

## Separate observations from reporting

**Decision** - Store one scoped observation per validated incoming request. Group equivalent observations by normalized capability ID when queried, using the validated original Telegram message identity for replay protection.

**Rationale** - [`_task_reply`](../../src/eshopi_agent/bot/runtime.py) constructs `Origin.delivery_key` from bot, chat and message, and [`_valid_origin`](../../src/eshopi_agent/bot/task_management.py) verifies its shape and scope. Store a digest in the observation ledger, mirroring [the existing context receipt pattern](../../src/eshopi_agent/persistence/conversation/context.py). Keep a separate constraint and session so a gap never consumes an action receipt or participates in a business workflow transaction.

**Alternatives considered** - A mutable aggregate counter would discard request history and make replay accounting more complex. A raw request archive is unnecessary and potentially sensitive.

## Keep the Telegram boundary small

**Decision** - Add two exact read-only commands in the existing task-mode ingress. Use the existing Bot authorization and message sending. A configured task mode with unavailable storage can show known catalog entries if projection is available. The gap report explicitly indicates when storage is unavailable.

**Rationale** - [`handle_update`](../../src/eshopi_agent/bot/runtime.py) already distinguishes callbacks, feedback anchors and ordinary text. Exact commands avoid changing ordinary conversation or requiring a provider call. The Bot can report known local configuration and approval prerequisites. It cannot infer runtime provider health or an unseen target's eligibility from flags.

**Alternatives considered** - A new admin interface, broad natural-language report matching, and background scans introduce routing or access decisions beyond the approved feature.
