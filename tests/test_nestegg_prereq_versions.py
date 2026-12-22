"""Install-Prereqs.ps1 item 8 (offline fix plan 12/22/2026): a program already on the PC at a version other than the pin is FAIL
and left as it is (the Tesseract rule), never a silent PASS. Runs the REAL Ensure function from the script under pwsh with the
program stubbed; the call-site pattern and pinned version are read from the script, not copied here.

Honest limit: this proves the comparison logic on text shaped like each tool's output. It does not prove the exact text a real
Windows Git / gh / Python prints (NOT CHECKED on Windows), and Poppler, the VC++ runtime and the GitHub CLI are deliberately not tightened. gh is left out because real evidence (Atrium #162, CI run 50984128085) showed a Windows runner at gh 2.107.0 against the pin 2.104.0: gh self-updates, and a newer gh is harmless here, so FAIL would be a false alarm."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

PS1 = Path(__file__).resolve().parents[1] / "tools" / "nestegg" / "Install-Prereqs.ps1"
PROBE = r"""
param([string]$Script, [string]$Have, [string]$Version, [string]$Pattern, [string]$Minor = '')
$errs = $null; $tok = $null
$ast = [System.Management.Automation.Language.Parser]::ParseFile($Script, [ref]$tok, [ref]$errs)
if ($errs.Count) { throw 'parse errors in Install-Prereqs.ps1' }
$ast.FindAll({ param($n) $n -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -eq 'Ensure' }, $true) |
    ForEach-Object { . ([scriptblock]::Create($_.Extent.Text)) }
if (-not (Get-Command Ensure -ErrorAction SilentlyContinue)) { throw 'Ensure not found in the script' }
function Row($s, $n, $m) { Write-Output "ROW $s" }
function Say($m) { }
function Refresh-Path { }
function winget { Write-Output 'WINGET-CALLED'; $global:LASTEXITCODE = 1 }
$script:found = @{}; $DryRun = $true
$find = { $Have }.GetNewClosure()
if ($Pattern) { Ensure 'X' $find 'X.X' $Version @() '(n)' 'k' $Pattern $Minor } else { Ensure 'X' $find 'X.X' $Version @() '(n)' 'k' }
"""

# (call-site name, text the Find function returns when the PINNED version is there)
TOOLS = [
    ("Python 3.13", r"C:\Users\x\AppData\Local\Programs\Python\Python313\python.exe ({v})"),
    ("Python 3.12", r"C:\Users\x\AppData\Local\Programs\Python\Python312\python.exe ({v})"),
    ("Git", "git version {v}.windows.1"),
]


def _pwsh() -> str | None:
    return os.environ.get("NESTEGG_TEST_PWSH") or shutil.which("pwsh")


def _callsite(name: str) -> tuple[str, str, str]:
    """(pinned version, HavePattern, MinorPattern) from the real `Ensure '<name>' ...` line."""
    line = next(ln for ln in PS1.read_text(encoding="utf-8").splitlines() if ln.strip().startswith(f"Ensure '{name}'"))
    quoted = re.findall(r"'([^']*)'", line)
    version = next(q for q in quoted if re.fullmatch(r"\d+(\.\d+)+", q))
    have = next((q for q in quoted if "{V}" in q), "")
    minor = next((q for q in quoted if "{M}" in q), "")
    return version, have, minor


def _run(tmp_path: Path, have: str, version: str, pattern: str, minor: str = "") -> str:
    probe = tmp_path / "probe.ps1"
    probe.write_text(PROBE, encoding="utf-8")
    r = subprocess.run([_pwsh(), "-NoProfile", "-File", str(probe), "-Script", str(PS1), "-Have", have, "-Version", version,
                        "-Pattern", pattern, "-Minor", minor], capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stdout + r.stderr
    return r.stdout


@pytest.mark.parametrize("name,shape", TOOLS)
def test_every_pinned_program_call_site_carries_a_version_pattern(name: str, shape: str) -> None:
    """Static, never skipped: the three checked call sites pass a pattern, or this check was silently undone."""
    version, pattern, _ = _callsite(name)
    assert pattern and "{V}" in pattern, f"{name}: no version pattern at the Ensure call site"
    assert re.search(pattern.replace("{V}", re.escape(version)), shape.format(v=version)), f"{name}: pattern does not match its own pinned output"


@pytest.mark.parametrize("name", ["Python 3.13", "Python 3.12"])
def test_python_call_sites_carry_a_same_minor_floor(name: str) -> None:
    version, _, minor = _callsite(name)
    assert minor and "{M}" in minor, f"{name}: the same-minor floor is missing"


@pytest.mark.skipif(_pwsh() is None, reason="needs a pwsh to run the real Ensure function")
@pytest.mark.parametrize("name,shape", TOOLS)
def test_a_present_program_at_another_version_warns_and_the_pinned_one_passes(tmp_path: Path, name: str, shape: str) -> None:
    version, pattern, minor = _callsite(name)
    head, last = version.rsplit(".", 1)
    for wrong in (shape.format(v=f"{head}.{int(last) + 1}"), shape.format(v=f"{version}9")):
        out = _run(tmp_path, wrong, version, pattern, minor).strip()
        assert out.startswith("ROW WARN"), f"{name}: another patch/version must WARN, never PASS or FAIL: {out}"
    assert _run(tmp_path, shape.format(v=version), version, pattern, minor).strip() == "ROW PASS", f"{name}: the pinned version must PASS"


@pytest.mark.skipif(_pwsh() is None, reason="needs a pwsh to run the real Ensure function")
@pytest.mark.parametrize("name,shape", [t for t in TOOLS if t[0].startswith("Python")])
def test_a_python_of_another_minor_is_a_fail(tmp_path: Path, name: str, shape: str) -> None:
    version, pattern, minor = _callsite(name)
    major, mn, _ = version.split(".")
    other = shape.format(v=f"{major}.{int(mn) + 1}.0")
    assert _run(tmp_path, other, version, pattern, minor).strip() == "ROW FAIL", f"{name}: another minor must FAIL"


@pytest.mark.skipif(_pwsh() is None, reason="needs a pwsh to run the real Ensure function")
def test_340s_real_readings(tmp_path: Path) -> None:
    """The PC lane's live read of 340 (12/22 about 11:58 PM CT): Python 3.13.12, Python 3.12.10, git 2.55.0.windows.4."""
    v, p, m = _callsite("Python 3.13")
    assert _run(tmp_path, r"C:\Program Files\Python313\python.exe (3.13.12)", v, p, m).strip().startswith("ROW WARN")
    v, p, m = _callsite("Python 3.12")
    assert _run(tmp_path, r"C:\Users\x\AppData\Local\Programs\Python\Python312\python.exe (3.12.10)", v, p, m).strip() == "ROW PASS"
    v, p, m = _callsite("Git")
    assert _run(tmp_path, "git version 2.55.0.windows.4", v, p, m).strip().startswith("ROW WARN")


@pytest.mark.skipif(_pwsh() is None, reason="needs a pwsh to run the real Ensure function")
def test_negative_control_without_a_pattern_the_old_rule_passes_any_version(tmp_path: Path) -> None:
    """Shows the harness can see a PASS: with no pattern (Poppler / VC++ / gh today) a wrong version still passes."""
    assert _run(tmp_path, "git version 1.0.0.windows.1", "2.56.1", "").strip() == "ROW PASS"
