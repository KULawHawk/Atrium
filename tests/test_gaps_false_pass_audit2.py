"""False-pass audit 2026-12-22 (round 2): a file the probe could not parse, or a folder git cannot read, must not read as clean."""

from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NESTEGG = ROOT / "tools" / "nestegg"


def _parts():
    spec = importlib.util.spec_from_file_location("install_parts_audit2", NESTEGG / "install_parts.py")
    m = importlib.util.module_from_spec(spec)
    sys.modules["install_parts_audit2"] = m
    spec.loader.exec_module(m)
    return m


def test_a_file_with_a_syntax_error_is_named_not_skipped(tmp_path: Path, monkeypatch) -> None:
    m = _parts()
    (tmp_path / "good.py").write_text("import json\n", encoding="utf-8")
    (tmp_path / "bad.py").write_text("import scipy (\n", encoding="utf-8")
    m.scan_imports([tmp_path], set())
    assert [p.name for p in m.LAST_UNPARSED] == ["bad.py"]
    monkeypatch.setattr(m, "closure", lambda repo, roots: ["-e", str(repo)])
    monkeypatch.setattr(m.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 0, "{}\n", ""))
    rep = m.Report()
    m.probe(rep, {"name": "P", "roots": ["."]}, tmp_path, Path("py"), set(), tmp_path / "l")
    assert rep.fails >= 1


def test_check_all_does_not_say_clean_when_git_cannot_answer(tmp_path: Path) -> None:
    spec = importlib.util.spec_from_file_location("check_all_audit2", ROOT / "scripts" / "check_all.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    assert m.dirty_state(tmp_path) == "unknown"  # not a git folder
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    assert m.dirty_state(tmp_path) == "no"
    (tmp_path / "x").write_text("x")
    assert m.dirty_state(tmp_path) == "yes"


def test_a_second_scan_does_not_report_the_first_scans_bad_files(tmp_path: Path) -> None:
    m = _parts()
    a, b = tmp_path / "a", tmp_path / "b"
    a.mkdir(), b.mkdir()
    (a / "bad.py").write_text("import scipy (\n", encoding="utf-8")
    (b / "ok.py").write_text("import json\n", encoding="utf-8")
    m.scan_imports([a], set())
    assert len(m.LAST_UNPARSED) == 1
    m.scan_imports([b], set())
    assert m.LAST_UNPARSED == []


def test_check_all_note_text_for_unknown_git_state() -> None:
    src = (ROOT / "scripts" / "check_all.py").read_text(encoding="utf-8")
    assert 'if dirty == "unknown":' in src and "git could not say whether the working tree is clean" in src
