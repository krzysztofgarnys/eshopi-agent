"""Command-line entry point for the background worker."""

from eshopi_agent.worker.runtime import main

if __name__ == "__main__":
    raise SystemExit(main())
