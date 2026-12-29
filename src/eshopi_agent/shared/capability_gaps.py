"""Safe, composable outcomes for capability discovery and report rendering."""

from typing import Final

AUTOMATIC_EMAIL_REPLIES: Final = "email.auto_reply"
ALLEGRO_STOCK_SYNC: Final = "allegro.stock_sync"

GAP_DESCRIPTIONS: Final = {
    AUTOMATIC_EMAIL_REPLIES: "Automatic email replies",
    ALLEGRO_STOCK_SYNC: "Allegro inventory synchronization",
}

# These generic terms bound what can leave interpretation and enter durable storage.
ACTIONS = ("export", "import", "translate", "archive", "synchronize")
OBJECTS = ("receipts", "invoices", "inventory", "orders", "products", "documents")
QUALIFIERS = ("csv", "pdf", "allegro")


def gap_description(capability_id: str) -> str | None:
    if capability_id in GAP_DESCRIPTIONS:
        return GAP_DESCRIPTIONS[capability_id]
    parts = capability_id.split(".")
    if len(parts) not in (2, 3):
        return None
    subject, action, *qualifier = parts
    if subject not in OBJECTS or action not in ACTIONS:
        return None
    if qualifier and qualifier[0] not in QUALIFIERS:
        return None
    label = f"{action.capitalize()} {subject}"
    return f"{label} ({qualifier[0].upper()})" if qualifier else label


def is_reviewed_gap(capability_id: str, description: str) -> bool:
    return GAP_DESCRIPTIONS.get(capability_id) == description
