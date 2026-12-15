"""Compatibility entry point for existing Telegram bot launch commands."""

from eshopi_agent.bot.runtime import main

if __name__ == "__main__":
    raise SystemExit(main())
