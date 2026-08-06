"""Canonical catalog truth replaces the retired components façade."""

from m13_py.server.hardware_catalog_v2 import load_hardware_catalog_v2


def test_every_catalog_row_has_one_canonical_identity_and_source() -> None:
    catalog = load_hardware_catalog_v2()
    rows = [
        *catalog.boards,
        *catalog.components,
        *catalog.protocols,
        *catalog.drivers,
        *catalog.endpoints,
    ]
    identities = [row.id for row in rows]
    assert len(identities) == len(set(identities))
    assert all("/" in identity for identity in identities)
    assert all(board.source_bsp and board.source_pin_map for board in catalog.boards)
    assert all(protocol.source_path for protocol in catalog.protocols)
    assert all(endpoint.source and endpoint.source_line > 0 for endpoint in catalog.endpoints)


def test_runtime_catalog_contains_no_migration_alias_fields() -> None:
    payload = load_hardware_catalog_v2().model_dump(mode="json")
    serialized = repr(payload)
    assert "legacy_id" not in serialized
    assert "legacy_aliases" not in serialized
    assert "migration_alias" not in serialized
