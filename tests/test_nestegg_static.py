"""Static guards for tools/nestegg (Nestegg phase 0 is READ-ONLY by promise).

The scripts do not run in CI, so these tests read the script text and hold it to
what its header promises: it installs nothing, changes no Windows setting, deletes
nothing, reads no secret, and always ends on one PASS/GAPS line.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

NESTEGG = Path(__file__).resolve().parents[1] / "tools" / "nestegg"
CHECK = NESTEGG / "Check-AdAstra.ps1"
CMD = NESTEGG / "Check AdAstra.cmd"

FORBIDDEN = {
    "deletes": r"\b(Remove-Item|rm|del|rmdir|rd|Clear-Content)\b",
    "installs": r"\b(winget\s+install|pip\s+install|Install-Package|Install-Module|msiexec|Start-Process)\b",
    "changes settings": r"\b(setx|Set-ItemProperty|New-ItemProperty|reg\s+add|Set-ExecutionPolicy|Enable-WindowsOptionalFeature|Set-Service)\b",
    "elevates": r"(-Verb\s+RunAs|runas\.exe)",
    "runs remote code": r"\b(Invoke-Expression|iex|DownloadString|Invoke-RestMethod)\b",
    "reads secrets": r"(ANTHROPIC_API_KEY|RUNPOD_API_KEY|Get-StoredCredential|CredRead|cmdkey|ConvertFrom-SecureString)",
}


def _code_lines(path: Path) -> list[str]:
    out = []
    for ln in path.read_text(encoding="ascii").splitlines():
        s = ln.strip()
        if s.startswith("#") or s.lower().startswith("rem "):
            continue
        out.append(ln)
    return out


def test_files_exist_and_are_ascii() -> None:
    # Windows PowerShell 5.1 misreads a BOM-less UTF-8 script; ASCII avoids that class.
    for p in (CHECK, CMD, NESTEGG / "README.md"):
        assert p.is_file(), p
    CHECK.read_text(encoding="ascii")
    CMD.read_text(encoding="ascii")


def test_check_script_is_read_only() -> None:
    code = "\n".join(_code_lines(CHECK))
    hits = {why: re.findall(pat, code, flags=re.IGNORECASE) for why, pat in FORBIDDEN.items()}
    assert {k: v for k, v in hits.items() if v} == {}


def test_only_write_is_its_own_report() -> None:
    code = "\n".join(_code_lines(CHECK))
    writes = re.findall(r"\b(Set-Content|Out-File|Add-Content|New-Item|Copy-Item|Move-Item)\b", code, flags=re.I)
    assert writes == ["Set-Content"]
    assert re.search(r"Set-Content -LiteralPath \$out\b", code)
    assert re.search(r"\$out = Join-Path \$dir \('nestegg_check_", code)


def test_network_is_head_only() -> None:
    code = "\n".join(_code_lines(CHECK))
    calls = re.findall(r"Invoke-WebRequest[^\n]*", code)
    assert calls and all("-Method Head" in c for c in calls)


def test_ends_on_one_verdict_line() -> None:
    code = CHECK.read_text(encoding="ascii")
    assert "'NESTEGG-CHECK: PASS'" in code
    assert '"NESTEGG-CHECK: GAPS $($script:gaps)"' in code
    assert code.rstrip().endswith("Write-Host $final")


def test_cmd_runs_the_check_beside_it() -> None:
    text = CMD.read_text(encoding="ascii")
    assert '"%~dp0Check-AdAstra.ps1"' in text
    assert b"\r\n" in CMD.read_bytes()  # cmd.exe files keep CRLF


# --- Phase 1: Install-Prereqs.ps1 -------------------------------------------------------------
PREREQS = NESTEGG / "Install-Prereqs.ps1"

PHASE1_FORBIDDEN = {k: v for k, v in FORBIDDEN.items() if k != "installs"}
PHASE1_FORBIDDEN["downloads by itself"] = r"\b(Invoke-WebRequest|Start-BitsTransfer|curl|wget|DownloadFile)\b"
PHASE1_FORBIDDEN["writes PATH permanently"] = r"SetEnvironmentVariable"


def test_prereqs_is_ascii_and_never_deletes_or_changes_settings() -> None:
    PREREQS.read_text(encoding="ascii")
    code = "\n".join(_code_lines(PREREQS))
    hits = {why: re.findall(pat, code, flags=re.IGNORECASE) for why, pat in PHASE1_FORBIDDEN.items()}
    assert {k: v for k, v in hits.items() if v} == {}


def test_prereqs_installs_only_through_winget_with_exact_ids() -> None:
    code = "\n".join(_code_lines(PREREQS))
    assert "@('install', '--id', $WingetId, '--exact', '--version', $Version, '--source', 'winget')" in code
    assert "if (-not $Version) { Row 'FAIL' $Name (\"not locked:" in code
    rows = re.findall(r"^\s*Ensure '[^']+'\s+\$\{function:Find-\w+\}\s+'([^']+)'\s+'([^']*)'", code, flags=re.M)
    ids = [i for i, _ in rows]
    assert dict(rows)["ArtifexSoftware.mutool"] == "1.23.0"
    assert ids == [
        "ArtifexSoftware.mutool",  # inside Ensure-Mutool: winget at the same pin only when no saved copy can be read
        "Python.Python.3.13",
        "Python.Python.3.12",
        "Git.Git",
        "GitHub.cli",
        "oschwartz10612.Poppler",
        "Microsoft.VCRedist.2015+.x64",
    ]


def test_mutool_comes_from_the_saved_copy_first_at_the_pinned_sha256() -> None:
    """Jake 7:53 PM CT 11/26, Decision 174 B: keep a saved copy of mutool 1.23.0 and pin the installer to it. The zip
    winget's manifest names is taken from the saved copies only (home copy, then the private release; never the
    original site from here), sha-checked, unpacked into the installer's own folder without overwriting, and only
    a mutool reporting 1.23.0 counts. winget at the same pin is the fallback when no saved copy can be read."""
    code = "\n".join(_code_lines(PREREQS))
    pins = json.loads((NESTEGG / "programs_pinned.json").read_text(encoding="utf-8"))["programs"]["mutool"]
    assert f"$MutoolZipSha256 = '{pins['sha256']}'" in code and f"$MutoolVersion = '{pins['version']}'" in code
    assert f"$MutoolZipName = '{pins['file_name']}'" in code and f"$MutoolZipRoot = '{pins['zip_root']}'" in code
    assert '$MutoolDir = Join-Path $env:LOCALAPPDATA "AdAstra\\tools\\mupdf-$MutoolVersion"' in code
    assert re.search(r"^\s*Ensure-Mutool\b", code, flags=re.M)
    fetch = code.index("saved_copies.py') fetch $MutoolZipSha256")
    check = code.index("if ($got -ne $MutoolZipSha256)")
    unpack = code.index("Expand-MutoolZip $zip $work")
    winget = code.index("Ensure 'MuPDF mutool' ${function:Find-MutoolLocked}")
    assert fetch < check < unpack < winget  # saved copy first, hash before unpack, winget last
    assert "ExtractToFile($e, $dest, $false)" in code  # never overwrites
    # unpacked into a sibling working folder, version read THERE, then renamed into place (reviewer 3 on #114)
    work = code.index('$work = "$MutoolDir.unpack-$stamp"')
    assert work < code.index("Expand-MutoolZip $zip $work") < code.index("$v = Mutool-Version $work") \
        < code.index("Rename-Item -LiteralPath $work") < code.index("$script:found['mutool_dir'] = $MutoolDir", work)
    assert "Expand-MutoolZip $zip $MutoolDir" not in code
    assert "runs is the found mutool with -v" in CHECK.read_text(encoding="ascii")
    assert "would land outside" in code  # no entry may climb out of the folder
    assert "if ($v -eq $MutoolVersion)" in code and "if ($ov -eq $MutoolVersion)" in code
    # the chosen mutool goes first on PATH for this window only (phase 2 inherits it); never a permanent change
    assert "$env:Path = \"$($script:found['mutool_dir']);$env:Path\"" in code
    assert code.index("$env:Path = \"$($script:found['mutool_dir'])") > code.rindex("Ensure-Mutool")
    # IN-18 stand-in: Tesseract and Poppler go on this window's PATH too, before the later phases start
    both = "foreach ($k in 'tesseract_dir', 'poppler_bin') { if ($script:found[$k]) { $env:Path = \"$($script:found[$k]);$env:Path\" } }"
    assert both in code and code.index(both) > code.rindex("Ensure-Mutool")


def test_programs_list_pins_every_installer_the_prereqs_script_uses() -> None:
    """Decision 174 B: every Windows program phase 1 installs has a pinned installer file for the saved copies,
    at the same version the script pins, and the Tesseract pin equals the script's recorded fingerprint."""
    code = "\n".join(_code_lines(PREREQS))
    progs = json.loads((NESTEGG / "programs_pinned.json").read_text(encoding="utf-8"))["programs"]
    rows = dict(re.findall(r"^\s*Ensure '[^']+'\s+\$\{function:Find-\w+\}\s+'([^']+)'\s+'([^']*)'", code, flags=re.M))
    for key, p in progs.items():
        assert re.fullmatch(r"[0-9a-f]{64}", p["sha256"]) and p["url"].startswith("https://"), key
        assert p["file_name"] == p["url"].rsplit("/", 1)[-1], key
        if p["winget_id"]:
            assert rows[p["winget_id"]] == p["version"], key
    assert set(rows) == {p["winget_id"] for p in progs.values() if p["winget_id"]}
    assert f"$TessSetupSha256 = '{progs['tesseract_dir']['sha256']}'" in code
    assert f"$TessVersion = '{progs['tesseract_dir']['version']}'" in code


def test_agreements_are_answered_only_behind_assume_yes() -> None:
    code = "\n".join(_code_lines(PREREQS))
    lines = [ln for ln in code.splitlines() if "accept-package-agreements" in ln or "accept-source-agreements" in ln]
    assert len(lines) == 1 and lines[0].strip().startswith("if ($AssumeYes)")
    for f in NESTEGG.glob("*.cmd"):
        assert "AssumeYes" not in f.read_text(encoding="ascii"), f


def test_dry_run_writes_nothing() -> None:
    code = PREREQS.read_text(encoding="ascii")
    # Every write (log folder, log lines, prereqs.json) sits behind "if (-not $DryRun)" or the
    # log path, which is only set inside that block; the installer call returns early on DryRun.
    assert code.count("if (-not $DryRun) {") == 2
    assert "if ($DryRun) { Row 'TODO'" in code
    assert code.index("$script:log = Join-Path $logDir") > code.index("if (-not $DryRun) {")


def test_prereqs_ends_on_one_verdict_line() -> None:
    code = PREREQS.read_text(encoding="ascii")
    assert "'NESTEGG-PREREQS: PASS'" in code
    assert '"NESTEGG-PREREQS: FAIL $($script:fails)"' in code
    assert code.rstrip().endswith("Say $final")


def test_no_double_quotes_inside_python_dash_c_text():
    """Windows PowerShell 5.1 strips embedded double quotes when calling a program,
    so a -c text with them becomes a Python syntax error (clean-Windows run 4)."""
    import re
    for name in ("Check-AdAstra.ps1", "Install-Prereqs.ps1"):
        text = (NESTEGG / name).read_text(encoding="utf-8")
        for m in re.finditer(r"'-c',\s*'([^']|'')*'", text):
            assert '"' not in m.group(0), (name, m.group(0))


def test_tesseract_is_locked_to_the_proven_version_and_never_downloaded() -> None:
    """Jake 11/22 10:45 PM: a version known to work, always keep the last known working copy. Tesseract
    5.4.0.20240606 (his PC) from UB Mannheim's own installer at a measured sha256, kept with the bundle."""
    code = "\n".join(_code_lines(PREREQS))
    assert "$TessVersion = '5.4.0.20240606'" in code
    assert re.search(r"^\s*Ensure-Tesseract\b", code, flags=re.M)
    assert "if ($v -eq $TessVersion)" in code and "left as it is" in code  # other versions FAIL, never changed
    assert "if ($TessSetupSha256 -notmatch '^[0-9a-f]{64}$')" in code and "not locked:" in code
    assert code.index("Get-FileHash -LiteralPath $kept") < code.index("Start-Process -FilePath $kept")
    assert "Check-TesseractData" in code and "--list-langs" in code and "'eng'" in code
    # Jake 11/22 11:21 PM, Decision 17 A: fingerprint written in; the kept copy is refused until the tesseract.exe
    # match with his working install is recorded; a mismatch after install is a FAIL.
    assert "$TessSetupSha256 = 'c885fff6998e0608ba4bb8ab51436e1c6775c2bafc2559a19b423e18678b60c9'" in code
    assert "$TessExeSha256 = 'babb405f4366b480d02cd8ff2bac8d497170f6c1711ce6f3d5d8bf0fb7fa6ed9'" in code
    assert re.search(r"^\$TessMatchShown = 'TESS-MATCH: PASS 2026-11-22 ", code, flags=re.M)  # recorded 11:23 PM
    assert code.index("if ($TessMatchShown -eq '')") < code.index("Start-Process -FilePath $kept")
    assert code.index("Start-Process -FilePath $kept") < code.index("if ($exe -ne $TessExeSha256)")
    assert "Get-AuthenticodeSignature" not in code  # fingerprints, never the (expired) signature
    # The setup wizard is the person's clicks; it runs silently (/S) only behind -AssumeYes (the test machine).
    assert "if ($AssumeYes) { $proc = Start-Process -FilePath $kept -ArgumentList '/S' -Wait -PassThru }" in code
    assert "else { $proc = Start-Process -FilePath $kept -Wait -PassThru }" in code


def test_windows_ci_fetches_the_tesseract_installer_and_checks_the_recorded_fingerprint() -> None:
    """Jake 11/23 12:17 AM, A: the test job downloads the official release file, checks it against the fingerprint
    written in Install-Prereqs.ps1, places it where the installer looks; a mismatch fails the job."""
    wf = (NESTEGG.parent.parent / ".github" / "workflows" / "nestegg-windows.yml").read_text(encoding="utf-8")
    assert "https://github.com/UB-Mannheim/tesseract/releases/download/v$tver/$tname" in wf
    assert "$TessSetupSha256 = '([0-9a-f]{64})'" in wf  # reads the one recorded fingerprint, no second copy
    assert 'if ($tgot -ne $tsha) {' in wf and "exit 1 }" in wf
    assert "'.adastra\\kept\\tesseract'" in wf
    # placed after the dry run (which must create nothing) and before the real install
    assert wf.index("the dry run created the install folder") < wf.index("Invoke-WebRequest -Uri") < wf.index("-AssumeYes *>&1")


def test_saved_copy_reproduction_must_fail_for_the_pc_reason_not_any_fail() -> None:
    """Decision 172 A (Jake, 11/26): the pre-#104 run must FAIL *and* show a cp312 file taken into Python 3.13."""
    wf = (NESTEGG.parent.parent / ".github" / "workflows" / "nestegg-windows.yml").read_text(encoding="utf-8")
    job = wf.split("  saved-copy-pcc:", 1)[1]
    assert "ref: 94a39300da6c0601cba0990c90654a70face81f5" in job
    assert "-notmatch '^SAVED-COPY-INSTALL: FAIL'" in job
    assert "files built for another Python were taken: .*-cp312-cp312-" in job
    assert "if ($why.Count -lt 1) {" in job and "exit 1 }" in job.split("if ($why.Count -lt 1) {", 1)[1].splitlines()[0]


def test_check_and_phase_one_look_for_poppler_in_the_same_places() -> None:
    """IN-11 self-check 11/28: Check-AdAstra said Poppler was a GAP while phase 1 found winget's per-user copy
    (25.07.0). A setup check must not disagree with the installer it describes (DEC-18): both search the env
    variables, PATH (pdftoppm) and the same folders, winget's package folder included."""
    check = "\n".join(_code_lines(CHECK))
    prereqs = "\n".join(_code_lines(PREREQS))
    for text in (check, prereqs):
        assert "Get-Command pdftoppm" in text
        assert "Microsoft\\WinGet\\Packages\\oschwartz10612.Poppler*" in text
        assert "'C:\\poppler*'" in text and "(Join-Path $env:ProgramFiles 'poppler*')" in text
        assert "'pdftoppm.exe'" in text and "Find-FirstFile" in text
    assert "unpacks a sha-checked copy" not in check  # phase 1 installs Poppler with winget, not an unzip


def test_free_space_is_checked_before_every_phase() -> None:
    """Reviewer 3, option A condition 6: a named free-space FAIL before each phase, so a low estimate stops between
    phases with the numbers, never partway through a write. Phase 3 counts linked bytes once (saved_copies held)."""
    code = "\n".join(_code_lines(NESTEGG / "Install-AdAstra.ps1"))
    for n in (1, 2, 3, 4):
        at = code.index(f"Need-Free 'phase {n}'")
        assert at < code.index(f"=== phase {n} of 4")
    assert "$Phase3WorstGB - (Held-GB)" in code and "saved_copies.py') held $InstallRoot" in code
    assert "{0} not started (free space and run again: finished work is kept)" in code
    assert "if ($DryRun) { return }" in code.split("function Need-Free", 1)[1].split("\n}", 1)[0]


def test_doctor_reports_the_home_copy_file_by_file() -> None:
    code = (NESTEGG / "install_finish.py").read_text(encoding="utf-8")
    assert "doctor_home_copy(rep, lay)" in code.split("def doctor(rep", 1)[1]
    assert "sc.home_report(home" in code


def test_no_script_walks_a_drive_by_recursing_on_a_wildcard_path() -> None:
    """CI on the pwsh 7 move (12/16): Check-AdAstra hung 15+ minutes (5 minutes already on Windows PowerShell 5.1) in the
    Poppler search, `Get-ChildItem -Path 'C:\\poppler*' -Recurse`. A wildcard path must be expanded first (Get-Item) and only
    the folders found searched, with -LiteralPath and a depth limit. No .ps1 may recurse on a -Path again."""
    import re

    for ps in sorted(NESTEGG.glob("*.ps1")):
        for ln in _code_lines(ps):
            assert not re.search(r"Get-ChildItem\s+-Path\b.*-Recurse", ln), f"{ps.name}: {ln.strip()}"
    for ps in (CHECK, PREREQS):
        text = "\n".join(_code_lines(ps))
        body = text.split("function Find-FirstFile", 1)[1].split("\n}", 1)[0]
        assert "Get-Item -Path $r" in body and "-LiteralPath $d.FullName -Recurse -Depth" in body


# ---- PowerShell 7 only (RULEBOOK PC-17): the guard at the top of the three scripts a person starts -------------------
GUARDED = ("Check-AdAstra.ps1", "Install-Prereqs.ps1", "Install-AdAstra.ps1")
PWSH7 = r"C:\Users\jmlee\Desktop\AL\tools\pwsh-7.6.11\pwsh.exe"
PWSH7_SHA256 = "d654a4b483453f5dde56c8529100387e3996023dce1c4b414156fdc0cc44b734"


def _guard_block(name: str) -> str:
    text = (NESTEGG / name).read_text(encoding="utf-8")
    start = text.index("# ---- PowerShell 7 only (PC-17)")
    end = text.index("    exit $LASTEXITCODE\n}\n", start) + len("    exit $LASTEXITCODE\n}\n")
    return text[start:end]


def test_each_script_a_person_starts_holds_the_pinned_pwsh7_guard_in_its_first_60_lines() -> None:
    for name in GUARDED:
        lines = (NESTEGG / name).read_text(encoding="utf-8").splitlines()
        head = "\n".join(lines[:60])
        assert "$PSVersionTable.PSVersion.Major -lt 7" in head, name
        assert PWSH7 in head and PWSH7_SHA256 in head, name
        assert "Test-Path -LiteralPath $Pwsh7" in head and "Get-FileHash -LiteralPath $Pwsh7" in head, name
        assert "ADASTRA_PWSH_RELAUNCHED" in head, name           # one relaunch, never a loop
        assert not re.search(r"(?im)^\s*#Requires\s+-Version", head), name   # that would stop a 5.x start instead of relaunching it


def test_no_nestegg_powershell_script_has_an_empty_catch_block() -> None:
    for ps in sorted(NESTEGG.glob("*.ps1")):
        bad = [i for i, ln in enumerate(ps.read_text(encoding="utf-8").splitlines(), 1) if re.search(r"catch\s*\{\s*\}", ln)]
        assert not bad, f"{ps.name}: empty catch at lines {bad}"


def _pwsh() -> str | None:
    import os
    import shutil
    return os.environ.get("NESTEGG_TEST_PWSH") or shutil.which("pwsh")


def _run_guard(tmp_path: Path, name: str, fake_major: int, pinned: Path, sha: str, relaunched: bool) -> tuple[int, str]:
    """Run the real guard block under pwsh with a fake version, a stand-in 'pinned pwsh' and a given sha256."""
    import os
    import subprocess
    block = _guard_block(name).replace("$PSVersionTable.PSVersion.Major -lt 7", f"{fake_major} -lt 7")
    block = block.replace(PWSH7, str(pinned)).replace(PWSH7_SHA256, sha)
    script = tmp_path / "guard_under_test.ps1"
    script.write_text("param([string]$InstallRoot = 'x', [switch]$DryRun, [int]$MinFreeGB = 20)\n" + block + "Write-Host 'GUARD: PASSED THROUGH'\n", encoding="utf-8")
    env = dict(os.environ)
    env.pop("ADASTRA_PWSH_RELAUNCHED", None)
    if relaunched:
        env["ADASTRA_PWSH_RELAUNCHED"] = "1"
    r = subprocess.run([_pwsh(), "-NoProfile", "-File", str(script), "-InstallRoot", "D:/y", "-DryRun"], capture_output=True, text=True, env=env, timeout=120)
    return r.returncode, r.stdout + r.stderr


import pytest  # noqa: E402


@pytest.mark.skipif(_pwsh() is None, reason="needs a pwsh to run the guard block")
@pytest.mark.parametrize("name", GUARDED)
def test_the_pwsh7_guard_relaunches_once_and_stops_in_every_other_case(tmp_path: Path, name: str) -> None:
    import hashlib
    stub = tmp_path / "pinned.sh"
    stub.write_text("#!/bin/sh\necho \"STUB-PWSH $@\"\n", encoding="utf-8")
    stub.chmod(0o755)
    good = hashlib.sha256(stub.read_bytes()).hexdigest()
    # pwsh 7 itself: straight through, nothing relaunched
    rc, out = _run_guard(tmp_path, name, 7, tmp_path / "absent", good, False)
    assert rc == 0 and "GUARD: PASSED THROUGH" in out and "STUB-PWSH" not in out
    # 5.x, pinned pwsh missing: stops and names the path
    rc, out = _run_guard(tmp_path, name, 5, tmp_path / "absent", good, False)
    assert rc == 1 and "was not found at" in out and "GUARD: PASSED THROUGH" not in out
    # 5.x, a file that is not the pinned pwsh (sha256 differs): stops, runs nothing
    rc, out = _run_guard(tmp_path, name, 5, stub, "0" * 64, False)
    assert rc == 1 and "sha256 differs" in out and "STUB-PWSH" not in out
    # 5.x, already relaunched once: stops (no loop)
    rc, out = _run_guard(tmp_path, name, 5, stub, good, True)
    assert rc == 1 and "still PowerShell" in out and "STUB-PWSH" not in out
    # 5.x, pinned pwsh present and verified: relaunches once with the bound parameters, its exit code is ours
    rc, out = _run_guard(tmp_path, name, 5, stub, good, False)
    assert rc == 0 and "STUB-PWSH -NoProfile -ExecutionPolicy Bypass -File" in out and "-InstallRoot D:/y" in out and "-DryRun" in out
    assert "GUARD: PASSED THROUGH" not in out


def test_done_stays_one_line_for_the_windows_proof_and_comes_before_the_trap() -> None:
    """ci_windows_proof check 10 cuts Done out of Install-AdAstra.ps1 by its first line (R3b B1 on #208), and the
    hoisted trap needs Done defined before anything can fail (R3b N1)."""
    import re as _re
    src = (NESTEGG / "Install-AdAstra.ps1").read_text(encoding="utf-8")
    line = _re.search(r"(?m)^function Done.*$", src).group(0)
    assert line.count("{") == line.count("}") and "& $script:WriteResult $Line" in line
    body = src.split("\n)\n", 1)[1]  # after the param block
    assert body.index("function Done") < body.index("$ErrorActionPreference = 'Stop'") < body.index("\ntrap {")


@pytest.mark.skipif(_pwsh() is None, reason="needs a pwsh to run the guard block")
def test_a_failed_pwsh7_relaunch_ends_with_its_own_fail_line(tmp_path: Path) -> None:
    """R3b N7 on #208: Done does not exist yet inside the guard, so a relaunch that cannot start must not reach the trap."""
    import hashlib
    stub = tmp_path / "not-a-program"
    stub.write_text("not a program", encoding="utf-8")   # right hash, cannot be started
    stub.chmod(0o755)
    rc, out = _run_guard(tmp_path, "Install-AdAstra.ps1", 5, stub, hashlib.sha256(stub.read_bytes()).hexdigest(), False)
    assert rc == 1 and "NESTEGG-INSTALL: FAIL - " in out and "could not be started" in out
    assert "Done" not in out and "GUARD: PASSED THROUGH" not in out


def test_the_pwsh7_relaunch_catches_its_own_failure() -> None:
    block = _guard_block("Install-AdAstra.ps1")   # also checked where no pwsh is installed
    assert "try { & $Pwsh7 @fwd } catch {" in block and "NESTEGG-INSTALL: FAIL - " in block and "Done " not in block

