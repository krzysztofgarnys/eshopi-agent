# Research: LLM Integration

## Provider and request

**Decision** ? Pin the official `openai==3.68.0` package and use one `AsyncOpenAI` client for
the Responses API. Published metadata declares Python 3.13 support. Resolve and verify the
lock against Telegram and the existing QA harness during implementation. The SDK's HTTPX2
transport is transitive and distinct from Telegram's HTTPX. [PyPI release](https://pypi.org/project/openai/3.68.0/)

Send `instructions` separately from role-labelled text input. Use `store=False`, explicitly
select the official OpenAI API base URL and disable redirects, omit tools and server-side conversation identifiers,
and set `max_output_tokens=512`. Accept only a completed usable text result.
[Responses API](https://developers.openai.com/api/reference/resources/responses/methods/create)

**Rationale** ? One async call with explicit local history fits the MVP. Streaming and
provider-managed conversation state add lifecycle and retention complexity.

## Deadline and diagnostics

**Decision** ? Apply an overall 10-second application deadline and configure a matching SDK
timeout with `max_retries=0`. Timeouts, rate limits, unusable output, and provider failures map
to a safe fallback. Cancellation during shutdown propagates. Suppress raw OpenAI, HTTPX,
HTTPCore, HTTPX2 and HTTPCore2 output using the existing allowlisted logger policy.
[Official SDK timeout and retry options](https://github.com/openai/openai-python#timeouts)

**Rationale** ? No retries keeps processing bounded and avoids repeating uncertain or billable
generation requests. Do not log request content, SDK exceptions, or provider bodies.

## Privacy and authorization

**Decision** ? Default to local acknowledgment until the operator explicitly opts in for the
configured private user. Build prompts only after the user and channel gate. `store=False`
disables Responses API storage for later retrieval. It does not guarantee that the provider
retains no data. Disclose the provider's applicable retention before opt-in.
[OpenAI data controls](https://developers.openai.com/api/docs/guides/your-data)

**Alternatives considered** ? Credential presence alone is insufficient proof of permission to
send conversation data. Always-on or persistent context exceeds scope. A configurable model
avoids assuming model access for the operator's project.
