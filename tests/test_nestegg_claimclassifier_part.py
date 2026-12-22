"""The claim classifier's own tests had no installer part (CP-14 gap 2/21): no environment the installer builds ran them."""

from __future__ import annotations

import json
from pathlib import Path

NESTEGG = Path(__file__).resolve().parents[1] / "tools" / "nestegg"
PARTS = {p["name"]: p for p in json.loads((NESTEGG / "parts.json").read_text(encoding="utf-8"))["parts"]}


def test_claimclassifier_is_a_part_whose_first_root_is_its_own_spoke() -> None:
    p = PARTS["claimclassifier"]
    assert p["roots"][0] == "conclave_infra_claimclassifier" and "conclave_contracts" in p["roots"]
    assert "obsidian" not in p.get("add_repos", []) and p["python"] == "3.13"  # vendored obsidian arrives via the closure; add_repos would double it


def test_its_list_locks_what_the_spoke_imports_and_obsidians_base_requirements() -> None:
    names = {ln.split("==")[0].lower() for ln in (NESTEGG / "locks" / "lists" / "claimclassifier_py3.13.txt").read_text(encoding="utf-8").splitlines() if "==" in ln}
    assert {"regex", "anthropic", "pdfplumber", "click", "pydantic", "spacy", "pytesseract"} <= names


def test_its_list_is_obsidians_plus_only_additions() -> None:
    lists = NESTEGG / "locks" / "lists"
    ob = set((lists / "obsidian_py3.13.txt").read_text(encoding="utf-8").split())
    cc = set((lists / "claimclassifier_py3.13.txt").read_text(encoding="utf-8").split())
    assert ob <= cc
