"""IN-11 v7c item 10: Install-AdAstra.ps1 leaves its verdict and result rows at a fixed name, never writing over one.

Runs the REAL script under pwsh with stand-ins for the parts that need Windows or the network: phase 1's script, the
``py`` launcher (a shell script printing rows) and the free-space reading. It does not prove the Windows run.
"""

from __future__ import annotations

import io
import importlib.util
import os
import shutil
import subprocess
from pathlib import Path

import pytest

NESTEGG = Path(__file__).resolve().parents[1] / "tools" / "nestegg"


def _pwsh() -> str | None:
    return os.environ.get("NESTEGG_TEST_PWSH") or shutil.which("pwsh")


_PY = """#!/bin/sh
case "$*" in
  *saved_copies.py*) echo 0 ;;
  *fetch_code.py*) echo "PASS  code                           five repos"; mkdir -p "$FAKE_SRC/Conclave" "$FAKE_SRC/locutus" "$FAKE_SRC/sequoia" "$FAKE_SRC/obsidian" "$FAKE_SRC/atrium" ;;
  *install_parts.py*) echo "chatter that is not a row"; echo "$FAKE_ROW"; echo "NESTEGG-PARTS: $FAKE_PARTS"; exit $FAKE_RC ;;
  *install_finish.py*) echo "NESTEGG-FINISH: PASS 1" ;;
esac
"""


def _setup(tmp_path: Path) -> tuple[Path, Path]:
    kit = tmp_path / "kit"
    kit.mkdir()
    text = (NESTEGG / "Install-AdAstra.ps1").read_text(encoding="ascii")
    head = "function Free-GB {"
    assert text.count(head) == 1
    (kit / "Install-AdAstra.ps1").write_text(text.replace(head, "function Free-GB { return 500 }\nfunction Unused-FreeGB {"), encoding="ascii")
    (kit / "Install-Prereqs.ps1").write_text("param([string]$InstallRoot, [switch]$DryRun)\nWrite-Host 'PASS  git   found'\nWrite-Host 'NESTEGG-PREREQS: PASS'\n")
    exe = tmp_path / "bin" / "py"
    exe.parent.mkdir()
    exe.write_text(_PY)
    exe.chmod(0o755)
    return kit / "Install-AdAstra.ps1", tmp_path / "AdAstra"


def _run(tmp_path: Path, script: Path, root: Path, row: str, rc: int, *extra: str) -> subprocess.CompletedProcess:
    env = dict(os.environ, PATH=f"{tmp_path / 'bin'}{os.pathsep}{os.environ['PATH']}", FAKE_ROW=row,
               FAKE_PARTS="PASS 1" if rc == 0 else "FAIL 1", FAKE_RC=str(rc), FAKE_SRC=str(root / "src"))
    return subprocess.run([_pwsh(), "-NoProfile", "-File", str(script), "-InstallRoot", str(root), *extra],
                          capture_output=True, text=True, env=env, timeout=120)


@pytest.mark.skipif(os.name == "nt", reason="the stand-in py launcher is a shell script")
def test_latest_result_holds_the_verdict_and_rows_and_the_earlier_one_is_kept(tmp_path: Path) -> None:
    if not _pwsh():
        pytest.skip("pwsh not installed here (set NESTEGG_TEST_PWSH)")
    script, root = _setup(tmp_path)
    first = _run(tmp_path, script, root, "PASS  contracts                      ok", 0)
    assert first.returncode == 0, first.stdout + first.stderr
    assert first.stdout.strip().splitlines()[-1] == "NESTEGG-INSTALL: PASS"
    assert "chatter that is not a row" in first.stdout  # still shown on screen
    latest = root / "out" / "LATEST_RESULT.txt"
    one = latest.read_text(encoding="utf-8")
    assert one.splitlines()[0] == "NESTEGG-INSTALL: PASS"
    for row in ("PASS  git   found", "PASS  code                           five repos",
                "PASS  contracts                      ok", "NESTEGG-PARTS: PASS 1", "NESTEGG-FINISH: PASS 1"):
        assert row in one.splitlines(), row
    assert "chatter" not in one
    assert [p.read_text(encoding="utf-8") for p in (root / "out").glob("RESULT_*.txt")] == [one]

    second = _run(tmp_path, script, root, "FAIL  contracts                      broke", 1)
    assert second.returncode == 1, second.stdout + second.stderr
    two = latest.read_text(encoding="utf-8")
    assert two.startswith("NESTEGG-INSTALL: FAIL - phase 3 exit 1") and "FAIL  contracts                      broke" in two
    kept = list((root / "out").glob("LATEST_RESULT.txt.kept-*"))
    assert [p.read_text(encoding="utf-8") for p in kept] == [one]  # renamed, not deleted or written over
    assert sorted(p.read_text(encoding="utf-8") for p in (root / "out").glob("RESULT_*.txt")) == sorted([one, two])
    assert not list((root / "out").glob("LATEST_RESULT.txt.new-*"))


@pytest.mark.skipif(os.name == "nt", reason="the stand-in py launcher is a shell script")
def test_a_dry_run_writes_no_result_file(tmp_path: Path) -> None:
    if not _pwsh():
        pytest.skip("pwsh not installed here (set NESTEGG_TEST_PWSH)")
    script, root = _setup(tmp_path)
    r = _run(tmp_path, script, root, "TODO  x", 0, "-DryRun")
    assert r.returncode == 0 and "DRY RUN" in r.stdout, r.stdout + r.stderr
    assert not (root / "out").exists()


def test_phase_output_is_utf8_only_when_the_installer_asks(monkeypatch) -> None:
    spec = importlib.util.spec_from_file_location("ce_utf8", NESTEGG / "child_env.py")
    ce = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ce)
    monkeypatch.delenv("ADASTRA_UTF8_STDOUT", raising=False)
    plain = io.TextIOWrapper(io.BytesIO(), encoding="cp1252")
    ce.utf8_stdout(plain)
    assert plain.encoding == "cp1252"
    monkeypatch.setenv("ADASTRA_UTF8_STDOUT", "1")
    ce.utf8_stdout(plain)
    assert plain.encoding == "utf-8" and plain.line_buffering
