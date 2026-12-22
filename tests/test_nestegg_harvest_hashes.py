"""harvest_hashes.py: a list folder with no exact pins examined nothing; that is a FAIL, never a PASS (DEC-18)."""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

HH = Path(__file__).resolve().parents[1] / "tools" / "nestegg" / "platform" / "harvest_hashes.py"


def _run(monkeypatch, *argv):
    spec = importlib.util.spec_from_file_location("harvest_hashes_t", HH)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    monkeypatch.setattr(sys, "argv", ["harvest_hashes.py", *argv])
    return m.main()


def test_no_pins_is_a_fail_and_the_existing_hash_list_is_not_touched(tmp_path, monkeypatch, capsys):
    lists, out = tmp_path / "lists", tmp_path / "out"
    lists.mkdir()
    out.mkdir()
    keep = out / "SHA256SUMS_win_amd64.txt"
    keep.write_text("abc  real-1.0-py3-none-any.whl\n", encoding="utf-8")
    rc = _run(monkeypatch, "--lists", str(lists), "--platform", "win_amd64", "--out", str(out))
    assert rc == 1 and "FAIL" in capsys.readouterr().out
    assert keep.read_text(encoding="utf-8") == "abc  real-1.0-py3-none-any.whl\n"


def test_missing_lists_folder_is_a_fail(tmp_path, monkeypatch):
    rc = _run(monkeypatch, "--lists", str(tmp_path / "nope"), "--platform", "win_amd64", "--out", str(tmp_path / "o"))
    assert rc == 1 and not (tmp_path / "o").exists()
