"""Static guards for the one-command install (Install-AdAstra.ps1, its .cmd, and the Doctor .cmd).

PowerShell does not run on CI's Linux runner, so the script text is held to what its header promises: phases in
order, a FAIL stops the next phase, a HOLD carries on and is reported, the person's own answers are never assumed,
nothing deleted, no Windows setting changed, no key read. The real Windows run is a press-Enter item on the PC.
"""

from __future__ import annotations

import re
from pathlib import Path

NESTEGG = Path(__file__).resolve().parents[1] / "tools" / "nestegg"
PS = NESTEGG / "Install-AdAstra.ps1"
CMDS = (NESTEGG / "Install AdAstra.cmd", NESTEGG / "Doctor AdAstra.cmd")

FORBIDDEN = {
    "deletes": r"\b(Remove-Item|rmdir|rd|del|Clear-Content)\b",
    "changes settings": r"\b(setx|Set-ItemProperty|New-ItemProperty|reg\s+add|Set-ExecutionPolicy|Set-Service)\b",
    "elevates": r"(-Verb\s+RunAs|runas\.exe)",
    "runs remote code": r"\b(Invoke-Expression|iex|DownloadString|Invoke-RestMethod|Invoke-WebRequest)\b",
    "reads secrets": r"(ANTHROPIC_API_KEY|RUNPOD_API_KEY|Get-StoredCredential|CredRead|cmdkey|keyring|partition_key)",
    "assumes yes": r"AssumeYes",
}


def _code(path: Path) -> str:
    out = []
    for ln in path.read_text(encoding="ascii").splitlines():
        s = ln.strip()
        if s.startswith("#") or s.lower().startswith("rem "):
            continue
        out.append(ln)
    return "\n".join(out)


def test_ascii_and_cmd_files_are_crlf() -> None:
    PS.read_text(encoding="ascii")  # Windows PowerShell 5.1 misreads BOM-less UTF-8; ASCII avoids that class
    for c in CMDS:
        raw = c.read_bytes()
        raw.decode("ascii")
        assert raw.count(b"\n") == raw.count(b"\r\n") and raw.endswith(b"\r\n"), c


def test_nothing_forbidden() -> None:
    for p in (PS, *CMDS):
        code = _code(p)
        hits = {why: re.findall(pat, code, flags=re.I) for why, pat in FORBIDDEN.items()}
        assert {k: v for k, v in hits.items() if v} == {}, p


def test_four_phases_in_order_each_fail_stops_the_next() -> None:
    code = _code(PS)
    order = [code.index(s) for s in ("Install-Prereqs.ps1", "fetch_code.py", "install_parts.py", "install_finish.py")]
    assert order == sorted(order)
    for stop in ("phase 2 not started", "phase 3 not started", "phase 4 not started"):
        assert stop in code
    assert code.count("$LASTEXITCODE") >= 4
    # exit 2 is a HOLD that carries on; anything else non-zero stops
    assert code.count("-eq 2) { $holds +=") == 3


def test_src_given_means_check_only_and_bundle_is_offline() -> None:
    code = _code(PS)
    assert "$checkOnly = [bool]$Src" in code
    assert re.search(r"if \(\$checkOnly\) \{\s*\$a2 = @\('-3\.13', '-I', \$fc, 'verify'", code)
    assert "'--bundle', $Bundle" in code and "bundle_manifest.json" in code
    assert "give -Src (clones already there) or -Bundle (offline code), not both" in code


def test_customized_asks_once_defaults_to_none_and_rejects_bad_input() -> None:
    code = _code(PS)
    assert code.count("Read-Host") == 1
    assert "or just press Enter for none" in code
    assert "is not one of the numbers 1 to" in code and "nothing was turned on" in code
    assert "readers --root $InstallRoot" in code  # the names come from the installed Conclave, never this script
    assert "'--readers-on', $ReadersOn" in code


def test_result_lines_never_a_silent_pass() -> None:
    code = _code(PS)
    for line in ("NESTEGG-INSTALL: PASS", "NESTEGG-INSTALL: HOLD", "NESTEGG-INSTALL: FAIL",
                 "NESTEGG-INSTALL: DRY RUN - nothing installed"):
        assert line in code
    assert code.rstrip().endswith("Done 'NESTEGG-INSTALL: PASS' 0")
    assert code.index("if ($DryRun) { Done 'NESTEGG-INSTALL: DRY RUN") < code.index("if ($holds)") \
        < code.rindex("NESTEGG-INSTALL: PASS")


def test_doctor_cmd_finds_the_install_root_from_its_own_place() -> None:
    body = (NESTEGG / "Doctor AdAstra.cmd").read_text(encoding="ascii")
    # <root>\src\atrium\tools\nestegg\Doctor AdAstra.cmd -> four folders up is <root>
    assert r'for %%I in ("%~dp0..\..\..\..") do set "ADASTRA_ROOT=%%~fI"' in body
    assert 'install_finish.py" doctor --root "%ADASTRA_ROOT%"' in body
    assert "Install-AdAstra.ps1" in (NESTEGG / "Install AdAstra.cmd").read_text(encoding="ascii")


def test_every_windows_entry_point_runs_the_pinned_pwsh_7_never_the_stock_powershell() -> None:
    """Every 340 kit runs PowerShell 7 only (RULEBOOK PC-17): the double-click .cmd files and the Windows proof."""
    for name, ps in (("Check AdAstra.cmd", "Check-AdAstra.ps1"), ("Install AdAstra.cmd", "Install-AdAstra.ps1")):
        body = (NESTEGG / name).read_text(encoding="ascii")
        code = [ln for ln in body.splitlines() if not ln.lstrip().lower().startswith("rem ")]
        assert not any(ln.lstrip().lower().startswith("powershell") for ln in code), name
        assert r"pwsh-7.6.11\pwsh.exe" in body and "if not defined ADASTRA_PWSH" in body
        assert 'if not exist "%ADASTRA_PWSH%"' in body and "exit /b 1" in body       # missing pwsh stops, never falls back
        assert f'"%ADASTRA_PWSH%" -NoProfile -ExecutionPolicy Bypass -File "%~dp0{ps}" %*' in body
    proof = (NESTEGG / "ci_windows_proof.py").read_text(encoding="utf-8")
    assert "powershell.exe" not in proof and 'shutil.which("pwsh")' in proof and "ADASTRA_PWSH" in proof
