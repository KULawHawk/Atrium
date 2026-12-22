"""contracts and e2e_regression: parts whose environments hold several spokes at once (CP-14 gaps 2, 9, 21)."""

from __future__ import annotations

import json
import re
from pathlib import Path

NESTEGG = Path(__file__).resolve().parents[1] / "tools" / "nestegg"
LISTS = NESTEGG / "locks" / "lists"
PARTS = {p["name"]: p for p in json.loads((NESTEGG / "parts.json").read_text(encoding="utf-8"))["parts"]}


def _pins(name: str) -> dict[str, str]:
    out = {}
    for ln in (LISTS / name).read_text(encoding="utf-8").splitlines():
        m = re.match(r"^([A-Za-z0-9_.-]+)==(\S+)", ln.strip())
        if m:
            out[re.sub(r"[-_.]+", "-", m.group(1).lower())] = m.group(2)
    return out


def test_both_parts_exist_with_their_own_spoke_first() -> None:
    assert PARTS["contracts"]["roots"][0] == "conclave_contracts"
    assert PARTS["e2e_regression"]["roots"] == ["conclave_integration_e2e_regression"]
    wiring = {"conclave_infra_votingengine", "conclave_harness_adapters", "conclave_integration_lens_roster",
              "conclave_sequoia_bridge", "conclave_integration_classifier_voting", "conclave_infra_apexbridge",
              "conclave_integration_e2e_regression"}
    assert wiring <= set(PARTS["contracts"]["roots"])  # test_clearance_wiring_pin.py drives all of these


def test_the_two_lists_are_one_pin_set() -> None:
    assert (LISTS / "contracts_py3.13.txt").read_bytes() == (LISTS / "e2e_regression_py3.13.txt").read_bytes()


def test_lens_pins_win_where_a_lens_requires_an_older_one() -> None:
    p = _pins("contracts_py3.13.txt")
    assert (p["pillow"], p["pdfplumber"], p["pdfminer-six"], p["pytesseract"], p["lxml"]) == ("10.4.0", "0.10.3", "20221105", "0.3.10", "5.4.0")


def test_every_pin_is_one_a_shipped_list_already_holds() -> None:
    """The union adds no version nobody ships: each name==version appears in some other list."""
    mine = _pins("contracts_py3.13.txt")
    others: dict[str, set[str]] = {}
    for f in LISTS.glob("*.txt"):
        if f.name in ("contracts_py3.13.txt", "e2e_regression_py3.13.txt"):
            continue
        for k, v in _pins(f.name).items():
            others.setdefault(k, set()).add(v)
    new = {k: v for k, v in mine.items() if v not in others.get(k, set())}
    assert not new, new


def test_obsidian_comes_from_the_closure_not_add_repos() -> None:
    """R2g 12/22: the real obsidian repo requires pillow>=11, pdfminer.six>=20250506, pytesseract>=0.3.13 (and the spaCy model),
    the lens packages in these lists need the older pins, so an env holding both fails the installer's own pip check.
    These parts therefore take obsidian only as the vendored subset, through the closure."""
    for name in ("contracts", "e2e_regression"):
        assert not {"obsidian", "locutus"} & set(PARTS[name].get("add_repos", [])), name  # vendored copies come through the closure
        assert not PARTS[name].get("models"), name
    p = _pins("contracts_py3.13.txt")
    assert tuple(p[k] for k in ("pillow", "pdfminer-six", "pytesseract")) == ("10.4.0", "20221105", "0.3.10")


def test_the_union_env_names_the_four_suites_it_also_runs() -> None:
    """lensrunner, printcheck, claimclass_pipeline and classifier_voting have no part of their own: the contracts env holds
    each of them (every one installs and collects there; their real suites pass there, RAN 12/22 on Linux)."""
    also = PARTS["contracts"]["also_runs"]
    assert set(also) == {"conclave_infra_lensrunner", "conclave_infra_printcheck",
                         "conclave_integration_claimclass_pipeline", "conclave_integration_classifier_voting"}
    for name in also:
        assert not any(name in p["roots"][:1] for n, p in PARTS.items() if n != "contracts"), name


def test_both_union_parts_name_tesseract_so_a_machine_without_it_fails_loudly() -> None:
    """e2e skips 90 of 203 tests when tesseract is not on PATH: the program row is what turns that into a FAIL, not a green skip."""
    for name in ("contracts", "e2e_regression"):
        assert "tesseract" in PARTS[name]["programs"], name
