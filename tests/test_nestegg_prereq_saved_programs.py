"""Install-Prereqs.ps1 installs Python 3.13/3.12, Git, GitHub CLI, Poppler and the VC++ runtime from the saved copy first
(offline fix plan 12/22/2026, coordinator ask). Runs the REAL saved-copy block of the script under pwsh with Windows pieces
stubbed (Start-Process, py, the Find function); reads pins from the real programs_pinned.json.

Honest limit: this proves the control flow (hash before run, no run on a mismatch, winget only when no copy can be read at
all, the zip unpack rules, no elevation by the script) on Linux pwsh. It does NOT prove that a real Python / Git / gh /
VC++ installer accepts these switches or that the Windows security box appears (NOT CHECKED on Windows), nor the real
Poppler folder layout beyond the zip's own listing (read from the real release zip: poppler-25.07.0/Library/bin/pdftoppm.exe)."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import zipfile
from pathlib import Path

import pytest

NESTEGG = Path(__file__).resolve().parents[1] / "tools" / "nestegg"
PS1 = NESTEGG / "Install-Prereqs.ps1"
PINS = json.loads((NESTEGG / "programs_pinned.json").read_text(encoding="utf-8"))["programs"]
KEYS = ["python", "python312", "git", "gh", "poppler_bin", "vcredist"]


def _pwsh() -> str | None:
    return os.environ.get("NESTEGG_TEST_PWSH") or shutil.which("pwsh")


def _block() -> str:
    text = PS1.read_text(encoding="utf-8")
    a = text.index("$script:PinFile = ")
    b = text.index("# --- One part: detect")
    return text[a:b]


STUBS = r"""
$ErrorActionPreference = 'Stop'
$script:fails = 0; $script:found = @{}; $stamp = 'T'
function Say($m) { Write-Host "SAY $m" }
function Row($s, $n, $m) { if ($s -eq 'FAIL') { $script:fails++ }; Write-Host "ROW $s $n | $m" }
function Refresh-Path { }
function Start-Process { param($FilePath, $ArgumentList, [switch]$Wait, [switch]$PassThru, $Verb)
    Write-Host "START $FilePath | $($ArgumentList -join ' ') | verb=$Verb"
    if ($env:T_MARKER) { Set-Content -LiteralPath $env:T_MARKER -Value 'x' }
    [pscustomobject]@{ ExitCode = 0 } }
function py { Write-Output "PY $($args -join ' ')"
    if ($env:T_FETCH_SRC) { New-Item -ItemType Directory -Force -Path (Split-Path -Parent $args[5]) | Out-Null; Copy-Item -LiteralPath $env:T_FETCH_SRC -Destination $args[5] } }
"""


def _run(tmp_path: Path, key: str, *, pinfile: Path | None = None, keep: bytes | None = None, fetch: bytes | None = None,
         have_after: str = "found", zipdir: Path | None = None, with_py: bool = True) -> str:
    pwsh = _pwsh()
    if not pwsh:
        pytest.skip("pwsh not installed here (set NESTEGG_TEST_PWSH)")
    root = tmp_path / "root"
    pin = PINS[key]
    if keep is not None:
        d = root / ".adastra" / "kept" / "programs"
        d.mkdir(parents=True, exist_ok=True)
        (d / pin["file_name"]).write_bytes(keep)
    env = dict(os.environ, T_MARKER=str(tmp_path / "marker"), LOCALAPPDATA=str(tmp_path / "lad"))
    if fetch is not None:
        (tmp_path / "fetch.bin").write_bytes(fetch)
        env["T_FETCH_SRC"] = str(tmp_path / "fetch.bin")
    over = ""
    over += f"$script:PinFile = '{pinfile if pinfile is not None else NESTEGG / 'programs_pinned.json'}'\n"
    if zipdir is not None:
        over += f"$SavedInstall.poppler_bin.Dir = '{zipdir}'\n"
    find = "{ if (Test-Path -LiteralPath $env:T_MARKER) { 'FOUND' } else { $null } }" if have_after == "found" else "{ $null }"
    if key == "poppler_bin":
        find = "{ if (Test-Path -LiteralPath (Join-Path $SavedInstall.poppler_bin.Dir 'Library/bin/pdftoppm.exe')) { 'FOUND' } else { $null } }"
    script = (STUBS + ("" if with_py else "Remove-Item function:py\n") + f"$InstallRoot = '{root}'\n" + _block() + over +
              f"$r = Install-FromSavedCopy 'X' '{key}' {find}\nWrite-Host \"RESULT $r\"\n")
    f = tmp_path / "probe_run.ps1"
    f.write_text(script, encoding="utf-8")
    env["PATH"] = env["PATH"]
    out = subprocess.run([pwsh, "-NoProfile", "-File", str(f)], capture_output=True, text=True, env=env, timeout=90)
    return out.stdout + out.stderr


def test_every_one_of_the_six_call_sites_names_its_saved_copy_key_and_the_pin_exists() -> None:
    code = PS1.read_text(encoding="utf-8")
    lines = {k: next(ln for ln in code.splitlines() if re.match(rf"\s*Ensure '", ln) and ln.rstrip().endswith(f"'{k}'") ) for k in KEYS}
    assert set(lines) == set(KEYS)
    for k in KEYS:
        assert re.fullmatch(r"[0-9a-f]{64}", PINS[k]["sha256"]) and PINS[k]["file_name"]
        assert f"{k} " in _block() or f"{k}=" in _block().replace(" ", "")


def test_the_script_never_elevates_itself_and_hashes_before_it_runs_anything() -> None:
    blk = _block()
    assert "RunAs" not in blk and "runas" not in blk.lower().replace("run as", "")
    assert blk.index("Get-FileHash -LiteralPath $savedFile") < blk.index("Start-Process -FilePath $savedFile")
    assert blk.index("Get-FileHash -LiteralPath $savedFile") < blk.index("Expand-ZipUnderRoot $savedFile")
    assert blk.index("Get-FileHash -LiteralPath $savedFile") < blk.index("Start-Process -FilePath 'msiexec.exe'")
    assert "Invoke-WebRequest" not in blk and "DownloadFile" not in blk  # saved copies only, never the original site


def test_a_present_copy_with_the_wrong_sha_is_fail_and_nothing_runs(tmp_path) -> None:
    out = _run(tmp_path, "git", keep=b"not the pinned installer")
    assert "ROW FAIL X" in out and "not the pinned" in out and "RESULT failed" in out
    assert "START" not in out and not (tmp_path / "marker").exists()


def test_a_wrong_sha_does_not_fall_back_to_winget(tmp_path) -> None:
    out = _run(tmp_path, "vcredist", keep=b"x")
    assert "RESULT failed" in out and "RESULT none" not in out


def test_a_kept_copy_with_the_pinned_sha_runs_with_the_vendors_switches_and_reports_pass(tmp_path, monkeypatch) -> None:
    body = b"installer bytes"
    pin = json.loads((NESTEGG / "programs_pinned.json").read_text(encoding="utf-8"))
    pin["programs"]["git"]["sha256"] = hashlib.sha256(body).hexdigest()
    pf = tmp_path / "pins.json"
    pf.write_text(json.dumps(pin), encoding="utf-8")
    out = _run(tmp_path, "git", pinfile=pf, keep=body)
    assert "START" in out and "/VERYSILENT /NORESTART /NOCANCEL /SP-" in out and "verb=" in out and "verb=RunAs" not in out
    assert "ROW PASS X" in out and "RESULT done" in out


def test_python_runs_per_user_without_touching_path(tmp_path) -> None:
    body = b"py"
    pin = json.loads((NESTEGG / "programs_pinned.json").read_text(encoding="utf-8"))
    pin["programs"]["python"]["sha256"] = hashlib.sha256(body).hexdigest()
    pf = tmp_path / "pins.json"
    pf.write_text(json.dumps(pin), encoding="utf-8")
    out = _run(tmp_path, "python", pinfile=pf, keep=body)
    assert "/quiet InstallAllUsers=0 Include_launcher=1 InstallLauncherAllUsers=0 PrependPath=0" in out and "RESULT done" in out


def test_the_msi_runs_through_msiexec_with_a_progress_bar_so_windows_can_ask(tmp_path) -> None:
    body = b"msi"
    pin = json.loads((NESTEGG / "programs_pinned.json").read_text(encoding="utf-8"))
    pin["programs"]["gh"]["sha256"] = hashlib.sha256(body).hexdigest()
    pf = tmp_path / "pins.json"
    pf.write_text(json.dumps(pin), encoding="utf-8")
    out = _run(tmp_path, "gh", pinfile=pf, keep=body)
    assert "START msiexec.exe | /i" in out and "/passive /norestart" in out and "/qn" not in out and "RESULT done" in out


def test_an_installer_that_leaves_nothing_behind_is_fail_not_pass(tmp_path) -> None:
    body = b"inst"
    pin = json.loads((NESTEGG / "programs_pinned.json").read_text(encoding="utf-8"))
    pin["programs"]["vcredist"]["sha256"] = hashlib.sha256(body).hexdigest()
    pf = tmp_path / "pins.json"
    pf.write_text(json.dumps(pin), encoding="utf-8")
    out = _run(tmp_path, "vcredist", pinfile=pf, keep=body, have_after="nothing")
    assert "ROW FAIL X" in out and "not found after the saved installer" in out and "RESULT failed" in out


def test_no_saved_copy_at_all_returns_none_so_winget_can_run_and_says_so(tmp_path) -> None:
    out = _run(tmp_path, "git")  # nothing kept, py fetch produces nothing
    assert "RESULT none" in out and "no saved copy of" in out and "using winget" in out and "START" not in out
    out2 = _run(tmp_path, "git", with_py=False)
    assert "RESULT none" in out2 and "no Python yet" in out2


def test_a_missing_or_malformed_pin_file_is_fail_not_winget(tmp_path) -> None:
    out = _run(tmp_path, "git", pinfile=tmp_path / "missing.json")
    assert "RESULT failed" in out and "is missing" in out and "winget was not tried" in out and "ROW FAIL X" in out
    bad = tmp_path / "bad.json"
    bad.write_text("{ not json", encoding="utf-8")
    out = _run(tmp_path, "git", pinfile=bad)
    assert "RESULT failed" in out and "could not be read" in out
    nosha = tmp_path / "nosha.json"
    nosha.write_text(json.dumps({"programs": {"git": {"file_name": "g.exe", "sha256": "xyz"}}}), encoding="utf-8")
    out = _run(tmp_path, "git", pinfile=nosha)
    assert "RESULT failed" in out and "no valid sha256" in out
    nokey = tmp_path / "nokey.json"
    nokey.write_text(json.dumps({"programs": {}}), encoding="utf-8")
    assert "has no entry for git" in _run(tmp_path, "git", pinfile=nokey)


def test_a_fetched_copy_is_hash_checked_before_it_runs(tmp_path) -> None:
    out = _run(tmp_path, "git", fetch=b"a different file")
    assert "PY -3.13 -I" in out and "fetch " + PINS["git"]["sha256"] in out
    assert "RESULT failed" in out and "START" not in out


def test_poppler_zip_unpacks_under_its_root_into_a_new_folder_and_never_over_one(tmp_path) -> None:
    zp = tmp_path / "pop.zip"
    with zipfile.ZipFile(zp, "w") as z:
        z.writestr("poppler-25.07.0/Library/bin/pdftoppm.exe", b"MZ")
        z.writestr("poppler-25.07.0/share/x.txt", b"t")
    pin = json.loads((NESTEGG / "programs_pinned.json").read_text(encoding="utf-8"))
    pin["programs"]["poppler_bin"]["sha256"] = hashlib.sha256(zp.read_bytes()).hexdigest()
    pf = tmp_path / "pins.json"
    pf.write_text(json.dumps(pin), encoding="utf-8")
    dest = tmp_path / "tools" / "poppler-25.07.0-0"
    dest.parent.mkdir()
    out = _run(tmp_path, "poppler_bin", pinfile=pf, keep=zp.read_bytes(), zipdir=dest)
    assert "RESULT done" in out and (dest / "Library" / "bin" / "pdftoppm.exe").read_bytes() == b"MZ"
    out2 = _run(tmp_path, "poppler_bin", pinfile=pf, keep=zp.read_bytes(), zipdir=dest)  # second time: folder exists, left as it is
    assert "already exists but the program was not found in it" in out2 and "RESULT failed" in out2


def test_a_zip_entry_outside_the_root_or_climbing_out_is_refused(tmp_path) -> None:
    for bad in ("evil/x.txt", "poppler-25.07.0/../../escape.txt"):
        zp = tmp_path / "bad.zip"
        with zipfile.ZipFile(zp, "w") as z:
            z.writestr(bad, b"x")
        pin = json.loads((NESTEGG / "programs_pinned.json").read_text(encoding="utf-8"))
        pin["programs"]["poppler_bin"]["sha256"] = hashlib.sha256(zp.read_bytes()).hexdigest()
        pf = tmp_path / "pins.json"
        pf.write_text(json.dumps(pin), encoding="utf-8")
        dest = tmp_path / f"t{abs(hash(bad))}" / "poppler-25.07.0-0"
        dest.parent.mkdir()
        out = _run(tmp_path, "poppler_bin", pinfile=pf, keep=zp.read_bytes(), zipdir=dest)
        assert "RESULT failed" in out and ("unexpected entry" in out or "would land outside" in out), out
        assert not (tmp_path / "escape.txt").exists()


def test_dry_run_text_says_saved_copy_first_for_the_six_and_winget_only_for_others() -> None:
    code = PS1.read_text(encoding="utf-8")
    assert "from the saved copy first (sha256 checked), else " in code
    assert code.count("$SavedKey)") >= 2


def _ensure_run(tmp_path: Path, key: str, body: bytes | None, pin_sha_of: bytes) -> str:
    """Drives the REAL Ensure function (not just Install-FromSavedCopy), with winget stubbed to shout if it is ever called."""
    pwsh = _pwsh()
    if not pwsh:
        pytest.skip("pwsh not installed here (set NESTEGG_TEST_PWSH)")
    text = PS1.read_text(encoding="utf-8")
    ensure = text[text.index("function Ensure("):text.index("# --- Tesseract: locked")]
    pin = json.loads((NESTEGG / "programs_pinned.json").read_text(encoding="utf-8"))
    pin["programs"][key]["sha256"] = hashlib.sha256(pin_sha_of).hexdigest()
    pf = tmp_path / "pins.json"
    pf.write_text(json.dumps(pin), encoding="utf-8")
    root = tmp_path / "root"
    if body is not None:
        d = root / ".adastra" / "kept" / "programs"
        d.mkdir(parents=True)
        (d / pin["programs"][key]["file_name"]).write_bytes(body)
    script = (STUBS + "function winget { Write-Host 'WINGET-CALLED'; $global:LASTEXITCODE = 1 }\n$DryRun = $false; $AssumeYes = $false\n"
              + f"$InstallRoot = '{root}'\n" + _block() + f"$script:PinFile = '{pf}'\n" + ensure +
              f"Ensure 'X' {{ if (Test-Path -LiteralPath $env:T_MARKER) {{ 'FOUND' }} else {{ $null }} }} 'X.X' '1.0' @() '(n)' '{key}' '' '' '{key}'\nWrite-Host \"FAILS $($script:fails)\"\n")
    f = tmp_path / "ensure_run.ps1"
    f.write_text(script, encoding="utf-8")
    env = dict(os.environ, T_MARKER=str(tmp_path / "marker"), LOCALAPPDATA=str(tmp_path / "lad"))
    out = subprocess.run([pwsh, "-NoProfile", "-File", str(f)], capture_output=True, text=True, env=env, timeout=90)
    return out.stdout + out.stderr


def test_ensure_with_a_wrong_sha_copy_stops_and_never_calls_winget(tmp_path) -> None:
    out = _ensure_run(tmp_path, "git", body=b"wrong bytes", pin_sha_of=b"the right bytes")
    assert "WINGET-CALLED" not in out and "ROW FAIL X" in out and "FAILS 1" in out and "START" not in out


def test_ensure_goes_to_winget_only_when_no_saved_copy_can_be_read(tmp_path) -> None:
    out = _ensure_run(tmp_path, "git", body=None, pin_sha_of=b"x")  # pins fine, no copy, no py result: falls to winget (said out loud)
    assert "WINGET-CALLED" in out  # the one case winget runs: no saved copy readable at all


def test_a_changed_saved_copy_is_fail_not_a_quiet_fall_to_winget(tmp_path) -> None:
    pwsh = _pwsh()
    if not pwsh:
        pytest.skip("pwsh not installed here (set NESTEGG_TEST_PWSH)")
    script = (STUBS.replace("function py {", "function py_old {") +
              "function py { Write-Output 'WARN  Git-2.56.1-64-bit.exe  home copy: copy changed: its bytes are not the pinned sha256'; Write-Output 'SAVED-COPY: FAIL x: not found' }\n"
              f"$InstallRoot = '{tmp_path / 'root'}'\n" + _block() + f"$script:PinFile = '{NESTEGG / 'programs_pinned.json'}'\n"
              "$r = Install-FromSavedCopy 'X' 'git' { $null }\nWrite-Host \"RESULT $r\"\n")
    f = tmp_path / "chg.ps1"
    f.write_text(script, encoding="utf-8")
    out = subprocess.run([pwsh, "-NoProfile", "-File", str(f)], capture_output=True, text=True, timeout=90, env=dict(os.environ, LOCALAPPDATA=str(tmp_path / "lad")))
    o = out.stdout + out.stderr
    assert "RESULT failed" in o and "could not be used" in o and "winget was not tried" in o and "START" not in o


def test_a_leftover_unpack_folder_is_never_taken_for_an_installed_poppler(tmp_path) -> None:
    """R3b/R3j B1: a failed unpack leaves poppler-25.07.0-0.unpack-<stamp>; Find-Poppler must not return it."""
    pwsh = _pwsh()
    if not pwsh:
        pytest.skip("pwsh not installed here (set NESTEGG_TEST_PWSH)")
    text = PS1.read_text(encoding="utf-8")
    funcs = text[text.index("function Find-FirstFile"):text.index("function Find-Mutool")]
    lad = tmp_path / "lad"
    def mk(name: str) -> Path:
        d = lad / "AdAstra" / "tools" / name  # pwsh turns the script's backslashes into '/' on Linux, so real nested folders match
        (d / "Library" / "bin").mkdir(parents=True)
        (d / "Library" / "bin" / "pdftoppm.exe").write_bytes(b"MZ")
        return d
    mk("poppler-25.07.0-0.unpack-20261222_040000")
    script = ("$env:CONCLAVE_POPPLER_BIN = ''; $env:CONCLAVE_POPPLER_DIR = ''\n" + funcs + "\n$r = Find-Poppler\nWrite-Host \"FIND-POPPLER: [$r]\"\n")
    f = tmp_path / "fp.ps1"
    f.write_text(script, encoding="utf-8")
    env = dict(os.environ, LOCALAPPDATA=str(lad), PATH="/nonexistent", ProgramFiles=str(tmp_path / "pf"))
    out = subprocess.run([pwsh, "-NoProfile", "-File", str(f)], capture_output=True, text=True, env=env, timeout=90)
    assert "FIND-POPPLER: []" in out.stdout, out.stdout + out.stderr
    mk("poppler-25.07.0-0")
    out = subprocess.run([pwsh, "-NoProfile", "-File", str(f)], capture_output=True, text=True, env=env, timeout=90)
    assert "FIND-POPPLER: [" in out.stdout and "unpack-2026" not in out.stdout and "poppler-25.07.0-0" in out.stdout, out.stdout


def test_unzip_never_overwrites_an_existing_file(tmp_path) -> None:
    pwsh = _pwsh()
    if not pwsh:
        pytest.skip("pwsh not installed here (set NESTEGG_TEST_PWSH)")
    zp = tmp_path / "z.zip"
    with zipfile.ZipFile(zp, "w") as z:
        z.writestr("poppler-25.07.0/a.txt", b"new")
    to = tmp_path / "to"
    to.mkdir()
    (to / "a.txt").write_bytes(b"old")
    text = PS1.read_text(encoding="utf-8")
    fn = text[text.index("function Expand-ZipUnderRoot"):text.index("function Install-FromSavedCopy")]
    script = fn + f"\ntry {{ Expand-ZipUnderRoot '{zp}' '{to}' 'poppler-25.07.0'; Write-Host 'EXPANDED' }} catch {{ Write-Host \"REFUSED $($_.Exception.Message)\" }}\n"
    f = tmp_path / "ex.ps1"
    f.write_text(script, encoding="utf-8")
    out = subprocess.run([pwsh, "-NoProfile", "-File", str(f)], capture_output=True, text=True, timeout=90).stdout
    assert "REFUSED" in out and (to / "a.txt").read_bytes() == b"old"


def test_an_existing_unpack_working_folder_is_fail_not_merged_into(tmp_path) -> None:
    body = b"zipish"
    pin = json.loads((NESTEGG / "programs_pinned.json").read_text(encoding="utf-8"))
    pin["programs"]["poppler_bin"]["sha256"] = hashlib.sha256(body).hexdigest()
    pf = tmp_path / "pins.json"
    pf.write_text(json.dumps(pin), encoding="utf-8")
    dest = tmp_path / "tools" / "poppler-25.07.0-0"
    (tmp_path / "tools" / "poppler-25.07.0-0.unpack-T").mkdir(parents=True)  # the probe's $stamp is 'T'
    out = _run(tmp_path, "poppler_bin", pinfile=pf, keep=body, zipdir=dest)
    assert "RESULT failed" in out and "not merged into" in out
