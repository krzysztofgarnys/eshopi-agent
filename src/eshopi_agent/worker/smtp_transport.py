"""Preserve the isolated child-process launch path."""

from eshopi_agent.integrations.smtp import run_smtp_child

if __name__ == "__main__":
    raise SystemExit(run_smtp_child())
