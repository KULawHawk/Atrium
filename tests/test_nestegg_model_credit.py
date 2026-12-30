"""B2: the phase-3 sized free-space gate may credit model files already in place, only when size AND sha256 match the pin.

Runs a COPY of tools/nestegg whose model manifests are small stand-ins, so the real saved_copies.py resolves real
destinations (install_parts rules) and hashes real files. The gate tests run the real Install-AdAstra.ps1 under pwsh
with stand-ins for phase 1, the ``py`` launcher and the free-space reading. It does not prove the Windows run.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

NESTEGG = Path(__file__).resolve().parents[1] / "tools" / "nestegg"
GB = 1024**3


def _pwsh() -> str | None:
    return os.environ.get("NESTEGG_TEST_PWSH") or shutil.which("pwsh")


def _pin(data: bytes) -> dict:
    return {"sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data)}


GOOD, OTHER = b"g" * 3000, b"o" * 5000


class Kit:
    def __init__(self, tmp: Path, monkeypatch) -> None:
        self.dir = tmp / "kit"
        shutil.copytree(NESTEGG, self.dir, ignore=shutil.ignore_patterns("__pycache__", "locks", "wheels"))
        self.root = tmp / "AdAstra"
        monkeypatch.setenv("HF_HOME", str(tmp / "hf"))
        monkeypatch.setenv("HOME", str(tmp / "home"))
        monkeypatch.setenv("USERPROFILE", str(tmp / "home"))
        monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp / "cfg"))
        for name in ("HF_HUB_CACHE", "APPDATA"):
            monkeypatch.delenv(name, raising=False)
        self.snap = tmp / "hf" / "hub" / "models--org--m" / "snapshots" / "rev1"
        self.pins({"a.bin": _pin(GOOD), "b.bin": _pin(OTHER)})
        (self.dir / "htrlens_models.json").write_text(json.dumps({
            "trocr": {"repo_id": "org/t", "revision": "r2", "files": {}},
            "kraken": {"cache_name": "k.mlmodel", **_pin(b"never placed")}}), encoding="utf-8")
        spec = importlib.util.spec_from_file_location(f"sc_credit_{id(self)}", self.dir / "saved_copies.py")
        self.sc = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.sc)

    def pins(self, files: dict, **more) -> None:
        model = {"source": "huggingface", "repo_id": "org/m", "revision": "rev1", "files": files, **more}
        (self.dir / "models_pinned.json").write_text(json.dumps({"readers": {"TableSurgeon": {"models": {"m": model}}}}),
                                                     encoding="utf-8")

    def put(self, name: str, data: bytes) -> Path:
        self.snap.mkdir(parents=True, exist_ok=True)
        (self.snap / name).write_bytes(data)
        return self.snap / name

    def reusable(self) -> tuple[int, int]:
        return self.sc.reusable(self.root)


@pytest.fixture
def kit(tmp_path: Path, monkeypatch) -> Kit:
    return Kit(tmp_path, monkeypatch)


def test_credit_counts_a_matching_file(kit: Kit) -> None:
    kit.put("a.bin", GOOD)
    assert kit.reusable() == (len(GOOD), 1)
    kit.put("b.bin", OTHER)
    assert kit.reusable() == (len(GOOD) + len(OTHER), 2)


@pytest.mark.parametrize("bad", [OTHER[:-1], b"X" + OTHER[1:], None], ids=["size", "sha256", "missing"])
def test_credit_is_zero_for_a_wrong_or_missing_file(kit: Kit, bad: bytes | None) -> None:
    kit.put("a.bin", GOOD)
    if bad is not None:
        kit.put("b.bin", bad)
    assert kit.reusable() == (len(GOOD), 1)


def test_credit_is_zero_for_an_unreadable_file(kit: Kit, monkeypatch) -> None:
    kit.put("a.bin", GOOD)
    kit.put("b.bin", OTHER)
    real = kit.sc.sha256_file

    def read(path: Path) -> str:
        if path.name == "b.bin":
            raise OSError("cannot read")
        return real(path)
    monkeypatch.setattr(kit.sc, "sha256_file", read)
    assert kit.reusable() == (len(GOOD), 1)


def test_credit_never_counts_bytes_the_install_folder_already_has(kit: Kit) -> None:
    kit.put("a.bin", GOOD)
    b = kit.put("b.bin", OTHER)
    (kit.root / "saved").mkdir(parents=True)
    os.link(b, kit.root / "saved" / "linked")  # a resumed run: Held-GB counts these bytes already
    assert kit.reusable() == (len(GOOD), 1)
    (kit.root / "saved" / _pin(GOOD)["sha256"]).write_bytes(GOOD)  # a separate home copy: counted by Held-GB too
    assert kit.reusable() == (0, 0)


def test_no_credit_on_another_drive_or_without_hard_links(kit: Kit, monkeypatch) -> None:
    kit.put("a.bin", GOOD)
    assert kit.reusable() == (len(GOOD), 1)
    monkeypatch.setattr(kit.sc, "_device", lambda _p: -1)
    assert kit.reusable() == (0, 0)
    monkeypatch.undo()
    monkeypatch.setenv("HF_HOME", str(kit.snap.parents[3]))
    monkeypatch.setattr(kit.sc, "_hard_links_possible", lambda _p: False)
    assert kit.reusable() == (0, 0)


def test_no_credit_where_the_installer_would_not_reuse_the_file(kit: Kit) -> None:
    kit.put("a.bin", GOOD)
    assert kit.reusable() == (len(GOOD), 1)
    for off in ({"unused_reason": "not loaded"}, {"settings_dir": {"env": "x"}}, {"not_placed_reason": "no"}):
        kit.pins({"a.bin": _pin(GOOD)}, **off)
        assert kit.reusable() == (0, 0), off


def test_real_manifest_destinations_follow_the_installer(tmp_path: Path, monkeypatch) -> None:
    spec = importlib.util.spec_from_file_location("sc_credit_real", NESTEGG / "saved_copies.py")
    sc = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(sc)
    monkeypatch.setenv("HF_HOME", str(tmp_path / "hf"))
    monkeypatch.delenv("HF_HUB_CACHE", raising=False)
    got = [str(d).replace("\\", "/") for d, _sha, _n in sc.pinned_destinations(tmp_path / "AdAstra")]
    assert any("/hf/hub/models--vidore--colpaligemma" in d for d in got)
    assert any("/.conclave/models/htrqwen/" in d for d in got)
    assert any(d.endswith("/10.5281_zenodo.10592716") for d in got)
    pins = json.loads((NESTEGG / "models_pinned.json").read_text(encoding="utf-8"))["readers"]["MarkerPdf"]["models"]
    surya = list(pins["surya_checkpoints"]["files"])  # only a built environment can name the folder these go in
    assert surya and not any(d.endswith("/" + name) for d in got for name in surya if name.count("/") >= 2)


# ---- the gate (the real Install-AdAstra.ps1) -----------------------------------------------------------------------

_PY = """#!/bin/sh
case "$*" in
  *saved_copies.py*reusable*) echo called >> "$FAKE_CALLS"; [ -n "$FAKE_REUSE_FAIL" ] && exit 1
      [ -n "$FAKE_REUSE" ] && { echo "$FAKE_REUSE"; exit 0; }
      exec "$FAKE_PYTHON" -I "$(dirname "$FAKE_SC")/saved_copies.py" reusable "$FAKE_ROOT" ;;
  *saved_copies.py*held*) echo "${FAKE_HELD:-0}" ;;
  *fetch_code.py*) echo "PASS  code                           five repos"; mkdir -p "$FAKE_SRC/Conclave" "$FAKE_SRC/locutus" "$FAKE_SRC/sequoia" "$FAKE_SRC/obsidian" "$FAKE_SRC/atrium" ;;
  *install_parts.py*) echo "NESTEGG-PARTS: PASS 1" ;;
  *install_finish.py*) echo "NESTEGG-FINISH: PASS 1" ;;
esac
"""


def _gate(kit: Kit, tmp: Path, free: float, *extra: str, **env: str):
    if os.name == "nt":
        pytest.skip("the stand-in py launcher is a shell script")
    if not _pwsh():
        pytest.skip("pwsh not installed here (set NESTEGG_TEST_PWSH)")
    script = kit.dir / "Install-AdAstra.ps1"
    text = (NESTEGG / "Install-AdAstra.ps1").read_text(encoding="ascii")
    assert text.count("function Free-GB {") == 1
    qual = "(Split-Path -Qualifier $InstallRoot)"  # a Linux path has no drive letter
    text = text.replace(qual, "'C:'")
    script.write_text(text.replace("function Free-GB {", f"function Free-GB {{ return {free} }}\nfunction Unused-FreeGB {{"),
                      encoding="ascii")
    (kit.dir / "Install-Prereqs.ps1").write_text(
        "param([string]$InstallRoot, [switch]$DryRun)\nWrite-Host 'NESTEGG-PREREQS: PASS'\n")
    exe = tmp / "bin" / "py"
    exe.parent.mkdir(exist_ok=True)
    exe.write_text(_PY)
    exe.chmod(0o755)
    calls = tmp / "calls"
    calls.unlink(missing_ok=True)
    full = dict(os.environ, PATH=f"{exe.parent}{os.pathsep}{os.environ['PATH']}", FAKE_CALLS=str(calls),
                FAKE_PYTHON=sys.executable, FAKE_SC=str(kit.dir / "saved_copies.py"), FAKE_ROOT=str(kit.root),
                FAKE_SRC=str(kit.root / "src"), **env)
    r = subprocess.run([_pwsh(), "-NoProfile", "-File", str(script), "-InstallRoot", str(kit.root), *extra],
                       capture_output=True, text=True, env=full, timeout=120)
    return r, calls.exists()


def _big_file(kit: Kit) -> None:
    """A pinned 1 GB stand-in model already in the profile cache (sparse: no real disk is used)."""
    kit.snap.mkdir(parents=True, exist_ok=True)
    with (kit.snap / "big.bin").open("wb") as fh:
        fh.truncate(GB)
    h = hashlib.sha256()
    for _ in range(1024):
        h.update(bytes(1 << 20))
    kit.pins({"big.bin": {"sha256": h.hexdigest(), "bytes": GB}})


ROW = "disk: 114.2 GB free + 1 GB already in place (1 files, sha256 checked) = 115.2; need 115"


def test_gate_passes_on_free_plus_credit_and_names_it(kit: Kit, tmp_path: Path) -> None:
    _big_file(kit)
    r, called = _gate(kit, tmp_path, 114.2)
    assert r.returncode == 0 and called, r.stdout + r.stderr
    assert "PASS  " + ROW in r.stdout and "hashing the model files already in place" in r.stdout
    assert "PASS  " + ROW in (kit.root / "out" / "LATEST_RESULT.txt").read_text(encoding="utf-8")


def test_gate_still_fails_when_free_plus_credit_is_short(kit: Kit, tmp_path: Path) -> None:
    _big_file(kit)
    r, _ = _gate(kit, tmp_path, 100)
    assert r.returncode == 1 and "=== phase 3 of 4" not in r.stdout, r.stdout + r.stderr
    last = r.stdout.strip().splitlines()[-1]
    assert last.startswith("NESTEGG-INSTALL: FAIL - phase 3 needs about 115 GB free")
    assert "disk: 100 GB free + 1 GB already in place (1 files, sha256 checked) = 101; need 115" in last


def test_gate_gets_no_credit_on_an_only_rerun(kit: Kit, tmp_path: Path) -> None:
    _big_file(kit)
    assert _gate(kit, tmp_path, 114.2)[0].returncode == 0
    r, called = _gate(kit, tmp_path, 114.2, "-Only", "TableSurgeon")
    assert r.returncode == 1 and not called and "already in place" not in r.stdout, r.stdout + r.stderr


def test_gate_gets_no_credit_when_the_count_fails(kit: Kit, tmp_path: Path) -> None:
    _big_file(kit)
    r, called = _gate(kit, tmp_path, 114.2, FAKE_REUSE_FAIL="1")
    assert r.returncode == 1 and called, r.stdout + r.stderr
    assert "114.2 GB free + 0 GB already in place (0 files" in r.stdout


def test_gate_keeps_the_5_gb_floor_and_hashes_only_when_short(kit: Kit, tmp_path: Path) -> None:
    _big_file(kit)
    r, called = _gate(kit, tmp_path, 4.5, FAKE_HELD="112")  # need = the 5 GB floor: a credit may not lower it
    assert r.returncode == 1 and not called, r.stdout + r.stderr
    r, called = _gate(kit, tmp_path, 120)
    assert r.returncode == 0 and not called and "already in place" not in r.stdout, r.stdout + r.stderr
    r, called = _gate(kit, tmp_path, 114.2)
    assert r.returncode == 0 and called, r.stdout + r.stderr


def _claim(gb: float) -> str:
    return f"REUSABLE {int(gb * GB) + 1} 3"  # +1 byte so the floor to 0.1 GB gives back gb


@pytest.mark.parametrize(("free", "passes"), [(60, True), (50, False)])
def test_gate_caps_the_credit_at_the_measured_models(kit: Kit, tmp_path: Path, free: int, passes: bool) -> None:
    r, called = _gate(kit, tmp_path, free, FAKE_REUSE=_claim(100))
    assert called and (r.returncode == 0) is passes, r.stdout + r.stderr
    assert (f"disk: {free} GB free + 59.1 GB already in place (3 files, sha256 checked; capped at 59.1 GB, the "
            f"measured models) = {free + 59.1:g}; need 115") in r.stdout


@pytest.mark.parametrize("gb", [59.0, 59.1])
def test_gate_leaves_a_credit_up_to_the_cap_unchanged(kit: Kit, tmp_path: Path, gb: float) -> None:
    r, _ = _gate(kit, tmp_path, 60, FAKE_REUSE=_claim(gb))
    assert r.returncode == 0 and "capped" not in r.stdout, r.stdout + r.stderr
    assert f"+ {gb:g} GB already in place (3 files, sha256 checked) = {60 + gb:g}; need 115" in r.stdout
