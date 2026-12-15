"""Compatibility entry point for existing worker launch commands."""

from eshopi_agent.worker.runtime import main

if __name__ == "__main__":
    raise SystemExit(main())
