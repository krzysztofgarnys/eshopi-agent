"""Preserve the isolated child-process launch path."""

from eshopi_agent.integrations.imap import run_imap_child

if __name__ == "__main__":
    raise SystemExit(run_imap_child())
