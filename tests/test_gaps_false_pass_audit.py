"""False-pass audit 2026-12-22: a check that examined nothing must not print PASS (Jake: no false result, no silent failure)."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import subprocess
import sys
from pathlib import Path

NESTEGG = Path(__file__).resolve().parents[1] / "tools" / "nestegg"
sys.path.insert(0, str(NESTEGG))
import saved_copies as sc  # noqa: E402


def _cfg() -> dict:
    return {"max_part_bytes": 10, "locations": [
        {"name": "packages-v1", "kind": "github_release", "repo": "o/r", "tag": "packages-v1", "until_published": True}]}


def test_check_folder_with_an_empty_index_is_not_a_pass(tmp_path: Path, capsys) -> None:
    (tmp_path / sc.INDEX).write_text("{}", encoding="utf-8")
    lines: list[str] = []
    rc = sc.check_folder(tmp_path, say=lines.append)
    assert rc == 1 and not any("PASS" in ln for ln in lines) and "FAIL" in lines[-1]


def test_pull_with_every_release_unpublished_is_not_a_pass(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(sc, "_gh_ok", lambda: True)
    monkeypatch.setattr(sc, "_release_exists", lambda repo, tag: False)
    lines: list[str] = []
    rc = sc.pull(tmp_path / "home", _cfg(), say=lines.append)
    assert rc == 1 and lines[-1].startswith("SAVED-COPIES: FAIL")


def _release(monkeypatch, tmp_path: Path) -> str:
    data = b"pkg"
    sha = hashlib.sha256(data).hexdigest()
    src = tmp_path / "rel"
    src.mkdir()
    (src / sha).write_bytes(data)
    entry = {sha: {"name": "pkg.whl", "bytes": len(data), "parts": []}}
    monkeypatch.setattr(sc, "_gh_ok", lambda: True)
    monkeypatch.setattr(sc, "_release_exists", lambda repo, tag: True)

    def fake_get(repo, tag, scratch):
        def get(nm):
            if nm == sc.INDEX:
                p = scratch / "idx.json"
                p.write_text(json.dumps(entry), encoding="utf-8")
                return p
            p = scratch / nm
            p.write_bytes((src / nm).read_bytes())
            return p
        return get
    monkeypatch.setattr(sc, "_release_get", fake_get)
    return sha


def test_pull_only_naming_a_sha_that_is_in_no_release_is_not_a_pass(tmp_path: Path, monkeypatch) -> None:
    _release(monkeypatch, tmp_path)
    lines: list[str] = []
    rc = sc.pull(tmp_path / "home", _cfg(), only={"deadbeef"}, say=lines.append)
    assert rc == 1 and lines[-1].startswith("SAVED-COPIES: FAIL") and "deadbeef" in "\n".join(lines)


def test_pull_only_with_a_real_sha_still_passes(tmp_path: Path, monkeypatch) -> None:
    sha = _release(monkeypatch, tmp_path)
    lines: list[str] = []
    assert sc.pull(tmp_path / "home", _cfg(), only={sha}, say=lines.append) == 0
    assert lines[-1] == "SAVED-COPIES: PASS"


def _parts():
    spec = importlib.util.spec_from_file_location("install_parts_audit", NESTEGG / "install_parts.py")
    m = importlib.util.module_from_spec(spec)
    sys.modules["install_parts_audit"] = m
    spec.loader.exec_module(m)
    return m


def test_probe_that_found_nothing_to_import_is_not_a_pass(tmp_path: Path, monkeypatch) -> None:
    m = _parts()
    monkeypatch.setattr(m, "scan_imports", lambda *a: ([], []))
    monkeypatch.setattr(m, "closure", lambda repo, roots: ["-e", str(repo / "spoke")])
    monkeypatch.setattr(m.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 0, "{}\n", ""))
    rep = m.Report()
    m.probe(rep, {"name": "P", "roots": ["spoke"]}, tmp_path, Path("py"), set(), tmp_path / "l")
    assert rep.fails == 1
