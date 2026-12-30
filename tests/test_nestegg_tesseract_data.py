"""Every data file programs_pinned.json lists for Tesseract (contained_files) must be in the Tesseract folder with its
pinned sha256, in phase 1 (Install-Prereqs.ps1, FAIL) and in the read-only check (Check-AdAstra.ps1, GAP). Runs the
REAL functions from the scripts under pwsh on a fake Tesseract folder and a fake pin file."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

NESTEGG = Path(__file__).resolve().parents[1] / "tools" / "nestegg"

# PC-17: on Windows (340) only the pinned pwsh 7.6.11 may start; a bare "pwsh" there is the 7.6.10 MSI.
# NESTEGG_TEST_PWSH names a pwsh by hand; else Windows uses the pinned path (or none), other systems the PATH one.
PINNED_PWSH = r"C:\Users\jmlee\Desktop\AL\tools\pwsh-7.6.11\pwsh.exe"
PWSH_ON_POSIX = "pwsh"


def _pwsh() -> str | None:
    named = os.environ.get("NESTEGG_TEST_PWSH")
    if named:
        return named
    if os.name == "nt":
        return PINNED_PWSH if Path(PINNED_PWSH).is_file() else None
    return shutil.which(PWSH_ON_POSIX)
PROBE = r"""
param([string]$Script, [string]$Dir, [string]$Pins)
$errs = $null; $tok = $null
$ast = [System.Management.Automation.Language.Parser]::ParseFile($Script, [ref]$tok, [ref]$errs)
if ($errs.Count) { throw 'parse errors' }
$wanted = 'Get-ProgramPin', 'Check-TesseractData', 'Check-TesseractFiles'
$ast.FindAll({ param($n) $n -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $wanted -contains $n.Name }, $true) |
    ForEach-Object { . ([scriptblock]::Create($_.Extent.Text)) }
function Row($s, $n, $m) { Write-Output "ROW $s $n | $m" }
$script:PinFile = $Pins
if (Get-Command Check-TesseractFiles -ErrorAction SilentlyContinue) { Check-TesseractFiles $Dir $Pins } else { Check-TesseractData $Dir }
"""
SCRIPTS = [("Install-Prereqs.ps1", "FAIL"), ("Check-AdAstra.ps1", "GAP")]
FILES = {"tessdata/eng.traineddata": b"eng data", "tessdata/osd.traineddata": b"osd data"}


def _run(tmp_path: Path, script: str, pins: str | None = None) -> list[str]:
    ps7 = _pwsh()
    if not ps7 or os.name == "nt":
        pytest.skip("needs a pwsh and a POSIX stand-in for tesseract.exe")
    if pins is None:
        pins = json.dumps({"programs": {"tesseract_dir": {"sha256": "0" * 64, "file_name": "t.exe", "contained_files": {
            n: {"sha256": hashlib.sha256(b).hexdigest()} for n, b in FILES.items()}}}})
    (tmp_path / "pins.json").write_text(pins, encoding="utf-8")
    exe = tmp_path / "tess" / "tesseract.exe"
    exe.write_text("#!/bin/sh\necho eng\n", encoding="ascii")
    exe.chmod(0o755)
    (tmp_path / "probe.ps1").write_text(PROBE, encoding="utf-8")
    r = subprocess.run([ps7, "-NoProfile", "-File", str(tmp_path / "probe.ps1"), "-Script", str(NESTEGG / script),
                        "-Dir", str(tmp_path / "tess"), "-Pins", str(tmp_path / "pins.json")],
                       capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stdout + r.stderr
    return [ln for ln in r.stdout.splitlines() if ln.startswith("ROW ") and "data file" in ln or " data pins " in ln]


def _folder(tmp_path: Path, files: dict[str, bytes]) -> None:
    (tmp_path / "tess" / "tessdata").mkdir(parents=True)
    for name, body in files.items():
        (tmp_path / "tess" / name).write_bytes(body)


@pytest.mark.parametrize("script,bad", SCRIPTS)
def test_both_data_files_present_pass(tmp_path: Path, script: str, bad: str) -> None:
    _folder(tmp_path, FILES)
    rows = _run(tmp_path, script)
    assert len(rows) == 2 and all(r.startswith("ROW PASS ") for r in rows), rows


@pytest.mark.parametrize("script,bad", SCRIPTS)
@pytest.mark.parametrize("case", ["missing", "wrong sha"])
def test_a_missing_or_different_data_file_is_named_and_never_passes(tmp_path: Path, script: str, bad: str, case: str) -> None:
    osd = "tessdata/osd.traineddata"
    _folder(tmp_path, {n: b for n, b in FILES.items() if n != osd} if case == "missing" else {**FILES, osd: b"other"})
    rows = _run(tmp_path, script)
    (row,) = [r for r in rows if osd in r]
    assert row.startswith(f"ROW {bad} ") and ("is missing" if case == "missing" else "is not the pinned") in row, rows
    assert sum(r.startswith("ROW PASS ") for r in rows) == 1, rows  # eng is still judged on its own


@pytest.mark.parametrize("script,bad", SCRIPTS)
@pytest.mark.parametrize("pins", ["not json", '{"programs": {"tesseract_dir": {"sha256": "' + "0" * 64 + '", "file_name": "t"}}}'])
def test_unreadable_or_empty_pins_never_pass(tmp_path: Path, script: str, bad: str, pins: str) -> None:
    _folder(tmp_path, FILES)
    rows = _run(tmp_path, script, pins)
    assert len(rows) == 1 and rows[0].startswith(f"ROW {bad} "), rows


def test_the_real_pin_file_lists_both_data_files() -> None:
    pinned = json.loads((NESTEGG / "programs_pinned.json").read_text(encoding="utf-8"))["programs"]["tesseract_dir"]
    assert set(FILES) <= set(pinned["contained_files"])


def test_the_check_script_calls_it() -> None:
    code = (NESTEGG / "Check-AdAstra.ps1").read_text(encoding="utf-8")
    assert "if ($tessFolder) { Check-TesseractFiles $tessFolder (Join-Path $PSScriptRoot 'programs_pinned.json') }" in code
