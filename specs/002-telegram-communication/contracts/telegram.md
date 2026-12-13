# Telegram Interaction Contract

Scope is one configured user and a private chat. Telegram supplies identity and chat
metadata. The bot sends replies only to the same checked incoming chat.

| Input | Result |
|---|---|
| New private `/start` from the configured user | One reply: `eshopi-agent is ready.` |
| New nonempty ordinary private text from the configured user | One reply: `Message received.` |
| Other sender, non-private chat, or missing identity, chat, or target | No reply and no application response evaluation. |
| Unsupported command, edited update, non-text input, or empty text | No reply. |
| Reply call has an uncertain outcome | Safe operator diagnostic. Pause that delivery for operator review without automatically resending. |

Responses contain no original message text. No broadcast, task interpretation, or durable
delivery guarantee is part of this contract.
