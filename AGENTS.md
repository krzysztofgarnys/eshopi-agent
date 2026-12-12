# Agent instructions

## Project context

- Follow the [ratified project constitution](.specify/memory/constitution.md).
- Read the [product vision](docs/product-vision.md) and relevant specifications and product
  documentation before proposing or implementing changes.
- Identify assumptions and unresolved decisions. Ask for clarification when a missing business
  requirement would affect scope or behavior. Never invent business requirements.

## Development workflow

- Follow the [Spec Kit workflow](.specify/workflows/speckit/workflow.yml). Specify the feature,
  plan the implementation, break the work into tasks, then implement.
- Begin feature implementation only after the specification and implementation plan are approved.
- Prefer the simplest maintainable solution. Keep changes in scope and avoid editing unrelated files.
- Never expose credentials or secrets. Follow the constitution's rules for credential handling.

## Verification and delivery

- Run applicable automated checks before reporting implementation as complete.
- Report modified files, test results, limitations, and unresolved issues. Identify any checks
  that could not be run.
- Obtain explicit user authorization before committing, pushing, or merging. Follow the
  constitution's human review requirement for merges.
