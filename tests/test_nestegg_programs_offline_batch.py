"""uv pins (three files) and the Tesseract language data, with a real contained-file proof (coordinator batch, 12/22)."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

NESTEGG = Path(__file__).resolve().parents[1] / "tools" / "nestegg"
HEX = re.compile(r"[0-9a-f]{64}")


def _build():
    spec = importlib.util.spec_from_file_location("bsr_offline", NESTEGG / "build_saved_release.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def _progs() -> dict:
    return json.loads((NESTEGG / "programs_pinned.json").read_text(encoding="utf-8"))["programs"]


def test_uv_is_pinned_for_windows_and_both_linux_machines() -> None:
    progs = _progs()
    want = {"uv_win": "uv-x86_64-pc-windows-msvc.zip", "uv_linux": "uv-x86_64-unknown-linux-gnu.tar.gz",
            "uv_linux_aarch64": "uv-aarch64-unknown-linux-gnu.tar.gz"}
    for key, fn in want.items():
        p = progs[key]
        assert p["file_name"] == fn and p["version"] == "0.11.32" and p["bytes"] > 1_000_000, key
        assert p["url"] == f"https://github.com/astral-sh/uv/releases/download/0.11.32/{fn}" and HEX.fullmatch(p["sha256"]), key
    assert len({progs[k]["sha256"] for k in want}) == 3
    names = {i["name"] for i in _build().program_items()}
    assert set(want.values()) <= names  # the programs build saves all three


def test_tessdata_hashes_are_pinned_under_the_pinned_installer() -> None:
    m = _build()
    items = m.program_contained_items()
    assert len(items) == 1 and items[0]["kind"] == "nsis"
    assert items[0]["parent"]["sha256"] == _progs()["tesseract_dir"]["sha256"]
    assert set(items[0]["children"]) == {"tessdata/eng.traineddata", "tessdata/osd.traineddata"}
    assert all(HEX.fullmatch(h) for h in items[0]["children"].values())


def test_a_bad_contained_files_pin_stops_the_build(tmp_path, monkeypatch) -> None:
    m = _build()
    (tmp_path / "programs_pinned.json").write_text(json.dumps({"programs": {"x": {"sha256": "a" * 64, "url": "https://e/x.exe", "file_name": "x.exe",
                                                                                   "contained_files": {"f": {"sha256": "nothex"}}}}}), encoding="utf-8")
    monkeypatch.setattr(m, "HERE", tmp_path)
    with pytest.raises(SystemExit) as e:
        m.program_contained_items()
    assert "contained_files needs a 64-hex sha256" in str(e.value)


def _fake_installer(tmp_path, body: bytes):
    seven = shutil.which("7z") or shutil.which("7zz") or shutil.which("7za")
    if not seven:
        pytest.skip("7z not installed here; the proof of an installer needs it (the build runner has it)")
    src = tmp_path / "src" / "tessdata"
    src.mkdir(parents=True)
    (src / "eng.traineddata").write_bytes(body)
    arc = tmp_path / "setup.7z"
    subprocess.run([seven, "a", str(arc), str(tmp_path / "src" / "tessdata")], check=True, capture_output=True)
    return arc, hashlib.sha256(arc.read_bytes()).hexdigest()


def test_the_proof_opens_an_installer_and_finds_the_file_or_says_it_is_missing(tmp_path) -> None:
    m = _build()
    body = b"language data"
    arc, psha = _fake_installer(tmp_path, body)
    item = {"kind": "nsis", "in": "programs_pinned.json", "parent": {"name": "setup.exe", "sha256": psha, "bytes": None, "url": "https://x/setup.exe"},
            "children": {"tessdata/eng.traineddata": hashlib.sha256(body).hexdigest()}}
    fetch = lambda url, dest: shutil.copy(arc, dest)
    assert m.prove_contained([item], fetch) == []
    item["children"] = {"tessdata/eng.traineddata": hashlib.sha256(b"other").hexdigest()}
    assert any("is not inside setup.exe" in p for p in m.prove_contained([item], fetch))


def test_without_7zip_the_installer_proof_fails_loudly_not_quietly(tmp_path, monkeypatch) -> None:
    m = _build()
    monkeypatch.setattr(m.shutil, "which", lambda name: None)
    p = tmp_path / "setup.exe"
    p.write_bytes(b"MZ")
    item = {"kind": "nsis", "in": "programs_pinned.json", "parent": {"name": "setup.exe", "sha256": hashlib.sha256(b"MZ").hexdigest(), "bytes": None, "url": "https://x/s"},
            "children": {"t": "1" * 64}}
    probs, line = m.proof_report([item], lambda url, dest: shutil.copy(p, dest))
    assert probs and "7-Zip" in probs[0] and line == "PROVED contained files: 0 of 1 in 0 parents (1 unproved)"


def test_main_runs_the_installer_proof_for_the_programs_build(monkeypatch, capsys) -> None:
    m = _build()
    seen = []
    monkeypatch.setattr(m, "program_contained_items", lambda: [{"kind": "nsis", "in": "p", "parent": {"name": "s.exe", "sha256": "1" * 64, "bytes": None, "url": "https://x/s"},
                                                                "children": {"t": "2" * 64}}])
    monkeypatch.setattr(m, "prove_contained", lambda items, fetch=None: seen.append(items) or ["p: t (sha256 222222222222...) is not inside s.exe"])
    monkeypatch.setattr(m, "program_items", lambda: [{"sha256": "3" * 64, "name": "z.exe", "bytes": 1, "url": "https://x/z.exe"}])
    monkeypatch.setattr(m, "release_assets", lambda repo, tag: set())
    monkeypatch.setattr(m.urllib.request, "urlretrieve", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("offline")))
    rc = m.main(["--repo", "o/r", "--kind", "programs"])
    out = capsys.readouterr().out
    assert rc == 1 and seen and "FAIL  contained file  p: t" in out and "PROVED contained files: 0 of 1 in 1 parents (1 unproved)" in out
