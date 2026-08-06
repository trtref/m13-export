#!/usr/bin/env python3
"""R3.15.3 — C++ ↔ Python MDB catalog parity tests.

The Python catalog (``m13_py.mdb.PARAMETERS``) and the C++ catalog
(``jihad_py.mdb`` exposed via ``m13_py.mdb.cpp``) are both generated from
the same ``docs/system/MDB.yaml`` source. These tests verify they agree
field-for-field on every parameter and command.

If the C++ extension is not built (or built without the ``mdb`` submodule),
the entire module is skipped — the Python tests in test_mdb_foundation.py
still cover the Python-only catalog.

@req SR-MDB-001 single source of truth
@req SR-MDB-005 Python ↔ YAML parity
@req SR-MDB-006 C++ ↔ Python catalog parity
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "py_glue"))

from m13_py import mdb  # noqa: E402

if mdb.cpp is None:
    pytest.skip(
        "jihad_py.mdb binding unavailable — rebuild py_glue/jihad_py to enable",
        allow_module_level=True,
    )

cpp = mdb.cpp


# ===========================================================================
# Schema identification parity
# ===========================================================================

class TestSchemaIdentification:
    def test_sha256_matches(self) -> None:
        assert cpp.schema_sha256() == mdb.SCHEMA_SHA256

    def test_version_matches(self) -> None:
        assert cpp.schema_version() == mdb.SCHEMA_VERSION

    def test_parameter_count_matches(self) -> None:
        assert cpp.parameter_count() == len(mdb.PARAMETERS)

    def test_command_count_matches(self) -> None:
        assert cpp.command_count() == len(mdb.COMMANDS)


# ===========================================================================
# Parameter catalog parity
# ===========================================================================

class TestParameterCatalogParity:
    def test_names_match(self) -> None:
        py_names = set(mdb.PARAMETERS.keys())
        cpp_names = set(cpp.parameter_names())
        assert py_names == cpp_names

    def test_categories_match(self) -> None:
        py_cats = sorted({p.category for p in mdb.PARAMETERS.values() if p.category})
        cpp_cats = sorted(cpp.categories())
        assert py_cats == cpp_cats

    def test_category_membership_matches(self) -> None:
        for cat in cpp.categories():
            py_in_cat = sorted([
                name for name, p in mdb.PARAMETERS.items()
                if p.category == cat
            ])
            cpp_in_cat = sorted(cpp.parameter_names_in_category(cat))
            assert py_in_cat == cpp_in_cat, f"category {cat!r} mismatch"

    @pytest.mark.parametrize("name", sorted(mdb.PARAMETERS.keys()))
    def test_parameter_field_parity(self, name: str) -> None:
        """For every parameter, every C++ field equals the Python field."""
        py = mdb.PARAMETERS[name]
        cp = cpp.get_parameter(name)
        assert cp.name == py.name
        assert cp.type == py.type
        assert cp.unit == py.unit
        assert cp.dal == py.dal
        assert cp.category == py.category
        assert cp.rate_hz == py.rate_hz
        assert cp.description_en == py.description_en
        assert cp.description_ar == py.description_ar
        # Range parity (None for non-numeric, exact tuple for numeric).
        assert cp.range == py.range, (
            f"{name}: C++ range={cp.range} != Python range={py.range}"
        )

    def test_unknown_parameter_raises(self) -> None:
        with pytest.raises(cpp.MdbLookupError):
            cpp.get_parameter("does_not_exist")

    def test_has_parameter_consistent(self) -> None:
        for name in mdb.PARAMETERS.keys():
            assert cpp.has_parameter(name)
        assert not cpp.has_parameter("definitely_not_a_param")


# ===========================================================================
# Command catalog parity
# ===========================================================================

class TestCommandCatalogParity:
    def test_command_names_match(self) -> None:
        assert set(cpp.command_names()) == set(mdb.COMMANDS.keys())

    @pytest.mark.parametrize("name", sorted(mdb.COMMANDS.keys()))
    def test_command_field_parity(self, name: str) -> None:
        py = mdb.COMMANDS[name]
        cp = cpp.get_command(name)
        assert cp.name == py.name
        assert cp.verification_required == py.verification_required
        assert cp.dal == py.dal
        assert cp.description_en == py.description_en
        assert cp.description_ar == py.description_ar

    def test_unknown_command_raises(self) -> None:
        with pytest.raises(cpp.MdbLookupError):
            cpp.get_command("cmd_unknown")


# ===========================================================================
# Component catalog parity (R3.15.7-ext-2)
# ===========================================================================

class TestComponentCatalogParity:
    def test_component_count_matches(self) -> None:
        assert cpp.component_count() == len(mdb.COMPONENTS)

    def test_component_ids_match(self) -> None:
        assert set(cpp.component_ids()) == set(mdb.COMPONENTS.keys())

    def test_component_ids_sorted(self) -> None:
        ids = cpp.component_ids()
        assert ids == sorted(ids)

    @pytest.mark.parametrize("slot_id", sorted(mdb.COMPONENTS.keys()))
    def test_component_field_parity(self, slot_id: str) -> None:
        """C++ ComponentMeta must mirror the Python dataclass byte-for-byte
        on every field, including srs_refs (R3.15.7-ext-3 added the flat
        ``kSrsRefs`` + offset-table encoding)."""
        py = mdb.COMPONENTS[slot_id]
        cp = cpp.get_component(slot_id)
        assert cp.id == py.id
        assert cp.kind == py.kind
        assert cp.label == py.label
        assert cp.dal == py.dal
        assert not hasattr(cp, "rate_hz"), (
            f"{slot_id}: ComponentMeta.rate_hz was retired by "
            "J-PIPELINE.E2E.12.2"
        )
        assert cp.description_en == py.description_en
        assert cp.description_ar == py.description_ar
        # R3.15.7-ext-3: order-preserving comparison so the C++ flat
        # encoding stays in lock-step with the Python tuple emission.
        assert list(cp.srs_refs) == list(py.srs_refs)

    def test_has_component_matches_python_keys(self) -> None:
        for slot_id in mdb.COMPONENTS.keys():
            assert cpp.has_component(slot_id)
        assert not cpp.has_component("definitely_not_a_slot")

    def test_unknown_component_raises(self) -> None:
        with pytest.raises(cpp.MdbLookupError):
            cpp.get_component("no_such_slot")

    def test_component_ids_by_kind_imu(self) -> None:
        """C++ kind filter must return the same set as Python filtering."""
        py_imus = sorted(cid for cid, c in mdb.COMPONENTS.items()
                         if c.kind == "imu")
        cpp_imus = cpp.component_ids_by_kind("imu")
        assert cpp_imus == py_imus

    @pytest.mark.parametrize("kind", [
        # "fts" REMOVED 2026-05-12 (HARDWARE_MASTER_PLAN.md v1.15) —
        # fire-and-forget tactical, no RF uplink. Mirror of
        # `tools/mdb_codegen.py::VALID_COMPONENT_KINDS`.
        "fc", "imu", "gps", "baro", "mag", "pitot",
        "servo", "pyro", "power", "battery", "comms", "storage",
    ])
    def test_component_ids_by_kind_parity(self, kind: str) -> None:
        py_set = sorted(cid for cid, c in mdb.COMPONENTS.items()
                        if c.kind == kind)
        assert cpp.component_ids_by_kind(kind) == py_set

    def test_component_ids_by_unknown_kind_empty(self) -> None:
        assert cpp.component_ids_by_kind("alien") == []


# ===========================================================================
# Component SR refs parity (R3.15.7-ext-3 — flat kSrsRefs)
# ===========================================================================

class TestComponentSrsRefsParity:
    @pytest.mark.parametrize("slot_id", sorted(mdb.COMPONENTS.keys()))
    def test_module_helper_matches_python(self, slot_id: str) -> None:
        py_refs = list(mdb.COMPONENTS[slot_id].srs_refs)
        cpp_refs = cpp.component_srs_refs(slot_id)
        assert cpp_refs == py_refs, (
            f"{slot_id}: C++ srs_refs {cpp_refs} != Python {py_refs}"
        )

    @pytest.mark.parametrize("slot_id", sorted(mdb.COMPONENTS.keys()))
    def test_property_matches_module_helper(self, slot_id: str) -> None:
        """`get_component(id).srs_refs` (property) must equal the module
        helper output. Catches divergence between the two pybind paths."""
        prop_refs = list(cpp.get_component(slot_id).srs_refs)
        helper_refs = cpp.component_srs_refs(slot_id)
        assert prop_refs == helper_refs

    def test_unknown_component_raises(self) -> None:
        with pytest.raises(cpp.MdbLookupError):
            cpp.component_srs_refs("no_such_slot_at_all")

    def test_every_slot_has_at_least_one_ref(self) -> None:
        for slot_id in mdb.COMPONENTS.keys():
            refs = cpp.component_srs_refs(slot_id)
            assert refs, f"{slot_id}: empty SR refs (MDB.yaml violation)"
            for r in refs:
                assert r, f"{slot_id}: blank SR ref in flat array"


# ===========================================================================
# Validation parity (Python ↔ C++ both reject the same out-of-range values)
# ===========================================================================

class TestValidationParity:
    def test_in_range_value_accepted_by_both(self) -> None:
        # mid-range value of mass_dry_kg
        p = mdb.PARAMETERS["mass_dry_kg"]
        mid = (p.range[0] + p.range[1]) * 0.5
        # Neither side raises
        mdb.validate_value("mass_dry_kg", mid)
        cpp.validate_double("mass_dry_kg", mid)

    def test_out_of_range_rejected_by_both(self) -> None:
        with pytest.raises(mdb.MdbValidationError):
            mdb.validate_value("mass_dry_kg", -10.0)
        with pytest.raises(cpp.MdbValidationError):
            cpp.validate_double("mass_dry_kg", -10.0)

    def test_unknown_name_rejected_by_both(self) -> None:
        with pytest.raises(mdb.MdbValidationError):
            mdb.validate_value("never_exists", 0.0)
        with pytest.raises(cpp.MdbLookupError):
            cpp.validate_double("never_exists", 0.0)

    def test_boundary_values_accepted_by_both(self) -> None:
        p = mdb.PARAMETERS["fin_angle_cmd_rad"]
        for val in (p.range[0], p.range[1]):
            mdb.validate_value("fin_angle_cmd_rad", val)
            cpp.validate_double("fin_angle_cmd_rad", val)

    def test_is_in_range_consistent(self) -> None:
        """is_in_range and validate_value should agree at boundaries."""
        for name, p in mdb.PARAMETERS.items():
            if p.range is None:
                continue
            lo, hi = p.range
            # Skip parameters where lo == hi (degenerate).
            if lo == hi:
                continue
            mid = (lo + hi) * 0.5
            assert cpp.is_in_range(name, mid), f"{name}: mid {mid} should be in"
            assert cpp.is_in_range(name, lo), f"{name}: lo {lo} should be in"
            assert cpp.is_in_range(name, hi), f"{name}: hi {hi} should be in"
            # Out-of-range tests (with tolerance for tight numeric bounds).
            margin = max(abs(hi - lo) * 1e-3, 1e-6)
            assert not cpp.is_in_range(name, lo - margin), (
                f"{name}: {lo - margin} should be out"
            )
            assert not cpp.is_in_range(name, hi + margin), (
                f"{name}: {hi + margin} should be out"
            )


# ===========================================================================
# Sanity: ranges have sensible ordering
# ===========================================================================

class TestSanity:
    @pytest.mark.parametrize("name", sorted(mdb.PARAMETERS.keys()))
    def test_range_min_le_max(self, name: str) -> None:
        p = cpp.get_parameter(name)
        if p.range is not None:
            assert p.range[0] <= p.range[1]

    def test_dal_values_are_valid(self) -> None:
        for name in cpp.parameter_names():
            assert cpp.get_parameter(name).dal in {"A", "B", "C", "D"}
        for name in cpp.command_names():
            assert cpp.get_command(name).dal in {"A", "B", "C", "D"}
