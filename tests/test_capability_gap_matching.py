import pytest

from eshopi_agent.bot.capabilities import tool_capability, validate_gap_id

CATALOG = (tool_capability("list_tasks", configured=True, approval_required=False),)


@pytest.mark.parametrize(
    ("proposed", "canonical_id", "label"),
    [
        ("email.auto_reply", "email.auto_reply", "Automatic email replies"),
        (
            "inventory.synchronize.allegro",
            "allegro.stock_sync",
            "Allegro inventory synchronization",
        ),
        (
            "allegro.stock_sync",
            "allegro.stock_sync",
            "Allegro inventory synchronization",
        ),
        (" RECEIPTS.EXPORT.CSV ", "receipts.export.csv", "Export receipts (CSV)"),
        ("orders.import.allegro", "orders.import.allegro", "Import orders (ALLEGRO)"),
        ("orders.export.allegro", "orders.export.allegro", "Export orders (ALLEGRO)"),
    ],
)
def test_canonicalize_bounded_gap_ids(
    proposed: str, canonical_id: str, label: str
) -> None:
    assert validate_gap_id(proposed, CATALOG) == (canonical_id, label)


@pytest.mark.parametrize(
    "proposed",
    [
        "orders.import.xlsx",
        "private@example.test",
        "orders.import\n",
        "orders.import.unknown",
    ],
)
def test_reject_unsafe_gap_ids(proposed: str) -> None:
    assert validate_gap_id(proposed, CATALOG) == "invalid_metadata"


@pytest.mark.parametrize(
    ("proposed", "implemented"),
    [
        ("inventory.synchronize.allegro", "allegro_stock_sync"),
        ("receipts.export.csv", "export_receipts"),
        ("email.auto_reply", "email_auto_reply"),
    ],
)
def test_gap_id_conflicts_with_disabled_implemented_capability(
    proposed: str, implemented: str
) -> None:
    catalog = (tool_capability(implemented, configured=False, approval_required=True),)
    assert validate_gap_id(proposed, catalog) == "implemented_conflict"
