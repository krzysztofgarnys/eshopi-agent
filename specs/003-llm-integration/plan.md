# Implementation Plan: LLM Integration

**Branch**: `003-llm-integration` | **Date**: 2026-12-13 | **Spec**: [spec.md](spec.md)

## Summary

Keep Feature 002's Telegram adapter and polling loop. Add a conversation orchestrator with
one asynchronous text-generation protocol and one OpenAI adapter. The provider has no tools
and cannot choose a recipient or authorize an operation.

## Technical Context

| Area | Decision |
|---|---|
| Runtime | Retain CPython 3.13.18 and uv 0.13.15. Pin `openai==3.68.0` without extras and update `uv.lock`. |
| Configuration | Use `ESHOPI_LLM_ENABLED`, `OPENAI_API_KEY`, `OPENAI_MODEL`, and `ESHOPI_SYSTEM_PROMPT`. Provider use defaults off. No default model. |
| Context | One in-memory deque for the authorized chat. Retain up to six confirmed user/assistant pairs. Limit the prompt, each user message, and each reply to 2,000 characters each. |
| Deadline | 10 seconds for the entire generation call, with SDK retries disabled. Cap provider output at 512 tokens and bound the rendered reply separately. |
| Testing | Existing local and CI checks. Mock LLM and Telegram calls. No live credentials in QA. |

## Constitution Check

| Principles | Before research | After design |
|---|---|---|
| I and II | Pass | One narrow provider interface, one provider adapter, and no new service. |
| III and IV | Pass | Approval precedes implementation. Tests cover success, gating, limits, denials, and failure recovery. |
| V and VI | Pass | Explicit opt-in and existing private-user authorization gate provider egress. Credentials never become prompt data. Generated text cannot trigger actions. |
| VII and VIII | Pass | No background jobs or durable work. Keep content-free correlated audit events. Never replay an uncertain Telegram delivery. |
| IX and X | Pass | Document operation, verify acceptance, and retain human review. |

## Project Structure

### Documentation (this feature)

[Specification](spec.md), [research](research.md), [data model](data-model.md),
[conversation contract](contracts/conversation.md), [quickstart](quickstart.md),
and [tasks](tasks.md).

### Source Code (repository root)

| Path | Responsibility |
|---|---|
| `src/eshopi_agent/bot/llm.py` | Provider-independent async protocol and typed request/result boundary. No SDK imports. |
| `src/eshopi_agent/bot/conversation.py` | Opt-in policy, input bounds, history, deadline and safe fallback. Commit context only after Telegram confirms delivery. |
| `src/eshopi_agent/bot/openai_llm.py` | Own one `AsyncOpenAI` client, map request/response fields, and convert provider failures into safe results. |
| `src/eshopi_agent/bot/runtime.py` | Reject unsupported or unauthorized messages before orchestration. Preserve `/start`, recheck the same chat before sending and close the provider with the process. |
| `tests/test_conversation.py`, `tests/test_openai_llm.py`, `tests/test_telegram_bot.py` | Policy and history, mocked SDK, and mocked end-to-end gating and recovery. |
| `pyproject.toml`, `uv.lock`, `.env.example`, `README.md` | Pin and lock the dependency and document safe opt-in. |

### Request path

Keep the existing identity gate. For eligible text, check opt-in and scope immediately before
sending content to OpenAI. Pass only the system instruction, recent pairs, and current text.
No Telegram IDs, credentials, tool definitions, or provider continuation IDs. Reject payloads
containing either configured key/token before LLM egress. Reject provider output containing
either configured secret before replying or retaining it. Operators must keep other secrets
out of prompts and messages. No arbitrary secret detection is promised.

Use one plain-text same-chat send with the Feature 002 recheck. Append history only on confirmed
delivery of a valid generated reply. Keep existing polling sequential. A generation in progress
can delay processing of later updates for up to the generation deadline.

## Complexity Tracking

No exceptions. Keep settings startup-scoped. No provider registry, streaming, tool execution,
database, background queue, or change to the QA workflow.
