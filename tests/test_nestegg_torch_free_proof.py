"""A part whose torch import the probe ignores must prove, in its own environment, that torch is absent, its lens
imports and the lens declares requires_gpu=False; any other answer is a FAIL, so the ignore cannot hide a real need."""
import importlib.util
import json
import os
import stat
from pathlib import Path

import pytest

NESTEGG = Path(__file__).resolve().parents[1] / "tools" / "nestegg"


def _mod():
    spec = importlib.util.spec_from_file_location("install_parts_tf", NESTEGG / "install_parts.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def _fake_py(tmp_path: Path, answer: dict) -> Path:
    py = tmp_path / "py"
    py.write_text(f"#!/bin/sh\necho '{json.dumps(answer)}'\n", encoding="utf-8")
    py.chmod(py.stat().st_mode | stat.S_IEXEC)
    return py


PART = {"name": "Lens", "probe_ignore": {"torch": "why"}, "torch_free_entry": "pkg.lens:L"}


@pytest.mark.skipif(os.name == "nt", reason="the fake interpreter is a shell script")
@pytest.mark.parametrize("answer, ok", [
    ({"torch_installed": False, "requires_gpu": False}, True),
    ({"torch_installed": False, "requires_gpu": True}, False),   # a GPU lens: the guarded import IS reached
    ({"torch_installed": True, "requires_gpu": False}, False),   # torch present: the ignore is not what it says
    ({"torch_installed": False, "error": "ModuleNotFoundError: pkg"}, False),
    ({"torch_installed": False}, False),                          # no answer on requires_gpu is not a pass
])
def test_proof_passes_only_on_the_exact_answer(tmp_path: Path, answer: dict, ok: bool) -> None:
    m = _mod()
    rep = m.Report()
    assert m.torch_free_proof(rep, PART, _fake_py(tmp_path, answer)) is ok
    assert (rep.fails == 0) is ok and (rep.passes == 1) is ok


def test_ignored_torch_without_an_entry_is_a_fail(tmp_path: Path) -> None:
    m = _mod()
    rep = m.Report()
    assert m.torch_free_proof(rep, {"name": "X", "probe_ignore": {"torch": "why"}}, Path("unused")) is False
    assert rep.fails == 1


def test_parts_without_ignored_torch_are_untouched() -> None:
    m = _mod()
    rep = m.Report()
    assert m.torch_free_proof(rep, {"name": "Y", "probe_ignore": {"peft": "why"}}, Path("unused")) is True
    assert rep.fails == rep.passes == 0


def test_the_four_v6l_parts_carry_the_proof_entry() -> None:
    parts = {p["name"]: p for p in json.loads((NESTEGG / "parts.json").read_text(encoding="utf-8"))["parts"]}
    for name in ("Adjudicator", "VisionClaude", "Hierarchy", "StructuredHeuristic"):
        assert "torch" in parts[name]["probe_ignore"] and parts[name]["torch_free_entry"].count(":") == 1
        assert "torch" not in parts[name]  # never given a torch build


def test_the_older_torch_ignores_are_a_pinned_set_and_pass_without_a_row() -> None:
    m = _mod()
    parts = json.loads((NESTEGG / "parts.json").read_text(encoding="utf-8"))["parts"]
    unproven = {p["name"] for p in parts if "torch" in p.get("probe_ignore", {}) and not p.get("torch_free_entry")}
    assert m.OLD_TORCH_IGNORE == unproven  # a new or renamed part that ignores torch must carry an entry
    for p in parts:
        if p["name"] in m.OLD_TORCH_IGNORE:
            rep = m.Report()
            assert m.torch_free_proof(rep, p, Path("unused")) is True and rep.fails == rep.passes == 0
