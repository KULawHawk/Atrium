"""Seven suite parts (CP-14 gap 21): spokes whose tests no earlier part ran."""

from __future__ import annotations

import json
import re
from pathlib import Path

NESTEGG = Path(__file__).resolve().parents[1] / "tools" / "nestegg"
LISTS = NESTEGG / "locks" / "lists"
PARTS = {p["name"]: p for p in json.loads((NESTEGG / "parts.json").read_text(encoding="utf-8"))["parts"]}
OWN = {
    "positional_match": "conclave_integration_positional_match",
    "htr_calibration": "conclave_integration_htr_calibration",
    "htr_fieldtype": "conclave_integration_htr_fieldtype",
    "stage1_triage": "conclave_integration_stage1_triage",
    "observatory_triage": "conclave_integration_observatory_triage",
    "test_harness": "conclave_test_harness",
    "vendor_obsidian": "conclave_vendor_obsidian[sealed]",
}


def test_each_part_exists_with_its_own_spoke_first() -> None:
    for name, root in OWN.items():
        assert PARTS[name]["roots"][0] == root, name
        assert (LISTS / f"{name}_py3.13.txt").is_file(), name


def _pins(name: str) -> set[str]:
    return {ln.strip() for ln in (LISTS / name).read_text(encoding="utf-8").splitlines() if "==" in ln}


def test_no_new_pin_every_line_is_already_in_a_shipped_list() -> None:
    shipped: set[str] = set()
    for f in LISTS.glob("*.txt"):
        if f.name.split("_py")[0] in OWN:
            continue
        shipped |= _pins(f.name)
    for name in OWN:
        assert not (_pins(f"{name}_py3.13.txt") - shipped), name


def test_positional_match_holds_the_votingengine_it_drives() -> None:
    assert "conclave_infra_votingengine" in PARTS["positional_match"]["roots"]
    assert (LISTS / "positional_match_py3.13.txt").read_bytes() == (LISTS / "votingengine_py3.13.txt").read_bytes()


def test_htr_calibration_takes_obsidian_through_the_closure_only() -> None:
    """add_repos obsidian would put the vendored and the real obsidian (one dist name) in one pip command: pip refuses."""
    p = PARTS["htr_calibration"]
    assert "obsidian" not in p.get("add_repos", [])
    assert (LISTS / "htr_calibration_py3.13.txt").read_bytes() == (LISTS / "obsidian_py3.13.txt").read_bytes()


def test_htr_fieldtype_list_is_empty_on_purpose() -> None:
    assert not [ln for ln in (LISTS / "htr_fieldtype_py3.13.txt").read_text(encoding="utf-8").splitlines() if ln.strip()]


def test_vendor_obsidian_carries_the_sealed_extra_pins() -> None:
    names = {re.split(r"==", ln)[0] for ln in _pins("vendor_obsidian_py3.13.txt")}
    assert {"cryptography", "argon2-cffi", "jsonschema", "rfc3339-validator"} <= names
