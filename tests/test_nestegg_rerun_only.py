"""A failed part costs a re-run of that part only: install_parts names every FAIL and HOLD part on one line with the
exact command, and Install-AdAstra.ps1 -Only passes the names to phase 3 and then runs phase 4 as usual."""
import importlib.util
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


def _mod():
    spec = importlib.util.spec_from_file_location("install_parts_rerun", NESTEGG / "install_parts.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def test_line_names_fail_and_hold_parts_and_the_command(tmp_path: Path) -> None:
    line = _mod().rerun_line(["MinerU", "harness_adapters"], ["Adjudicator"], 2, tmp_path / "envs", tmp_path / "src")
    assert line.startswith("NESTEGG-PARTS RE-RUN: FAIL parts: MinerU,harness_adapters; HOLD parts: Adjudicator;")
    assert f'-InstallRoot "{tmp_path}" -Src "{tmp_path / "src"}" -Only MinerU,harness_adapters' in line
    assert "outside any part" not in line


def test_fail_rows_outside_parts_are_counted_never_hidden(tmp_path: Path) -> None:
    line = _mod().rerun_line(["MinerU"], [], 3, tmp_path / "envs", tmp_path / "src")
    assert "2 FAIL row(s) outside any part" in line and "-Only MinerU" in line
    line = _mod().rerun_line([], [], 1, tmp_path / "envs", tmp_path / "src")
    assert "FAIL parts: none" in line and "1 FAIL row(s) outside any part" in line and "-Only" not in line


def test_main_prints_the_line_before_the_result_line(tmp_path: Path, capsys) -> None:
    rc = _mod().main(["--src", str(tmp_path), "--envs", str(tmp_path / "e"), "--only", "atrium,NoSuchPart"])
    lines = capsys.readouterr().out.rstrip().splitlines()
    assert rc == 1 and lines[-1].startswith("NESTEGG-PARTS: FAIL")
    assert lines[-2].startswith("NESTEGG-PARTS RE-RUN: FAIL parts: atrium;")  # source folder missing = a part FAIL
    assert "1 FAIL row(s) outside any part" in lines[-2]  # NoSuchPart is a FAIL row, not a part


def test_install_ps1_passes_only_to_phase_3() -> None:
    ps = (NESTEGG / "Install-AdAstra.ps1").read_text(encoding="utf-8")
    assert "[string]$Only = ''" in ps
    assert "if ($Only) { $a3 += @('--only', $Only) }" in ps
    assert ps.index("$a3 += @('--only', $Only)") < ps.index("& py @a3") < ps.index("$a4 = @(")
    assert "--only" not in ps.split("$a4 = @(")[1]  # phase 4 is the same whole-install finish either way


def test_a_partial_run_never_ends_pass() -> None:
    ps = (NESTEGG / "Install-AdAstra.ps1").read_text(encoding="utf-8")
    hold = "if ($Only -and -not $DryRun) { $holds += (\"phase 3 (partial re-run of {0}; other parts checked, not rebuilt)\" -f $Only)"
    assert hold in ps
    assert ps.index("& py @a3") < ps.index(hold) < ps.index("$a4 = @(")  # counted before phase 4 and the result line
    assert "or a partial -Only run" in ps


def test_the_command_reminds_to_repeat_the_first_runs_flags(tmp_path: Path) -> None:
    line = _mod().rerun_line(["MinerU"], [], 1, tmp_path / "envs", tmp_path / "src")
    assert "-NoDesktop, -Bundle, -ReadersOn, -Customized" in line


def test_install_ps1_refuses_unknown_options_before_anything_runs(tmp_path: Path) -> None:
    ps = (NESTEGG / "Install-AdAstra.ps1").read_text(encoding="utf-8")
    refuse = ps.index("if ($refused.Count -gt 0)")
    assert "[CmdletBinding(PositionalBinding=$false)]" in ps[:refuse]
    assert refuse < ps.index("$Pwsh7 = ") and "nothing was done" in ps[refuse:refuse + 400]
    ps7 = _pwsh()
    if not ps7:
        return  # the text checks above still hold; the run below needs a pwsh
    r = subprocess.run([ps7, "-NoProfile", "-File", str(NESTEGG / "Install-AdAstra.ps1"), "-InstallRoot", str(tmp_path / "r"),
                        "-Onyl", "workbench"], capture_output=True, text=True, timeout=120)
    assert r.returncode == 1 and "NESTEGG-INSTALL: FAIL - unknown option(s) or stray word(s): -Onyl workbench" in r.stdout
    assert not (tmp_path / "r").exists()
    # A stray word (a space where -Only needs a comma) must not bind to -InstallRoot by position (R3b, 12/30).
    home = tmp_path / "home"
    home.mkdir()
    r = subprocess.run([ps7, "-NoProfile", "-File", str(NESTEGG / "Install-AdAstra.ps1"), "-Only", "workbench", "reviewconsole"],
                       capture_output=True, text=True, timeout=120, cwd=tmp_path, env={**os.environ, "USERPROFILE": str(home)})
    assert r.returncode == 1 and "stray word(s): reviewconsole" in r.stdout, r.stdout + r.stderr
    assert not (tmp_path / "reviewconsole").exists() and not (home / "AdAstra").exists()


@pytest.mark.parametrize("extra", [["-Verbose"], ["-ErrorAction", "SilentlyContinue"], ["-vb"]])
def test_install_ps1_refuses_common_parameters(tmp_path: Path, extra: list[str]) -> None:
    ps7 = _pwsh()
    if not ps7:
        pytest.skip("needs a pwsh")
    r = subprocess.run([ps7, "-NoProfile", "-File", str(NESTEGG / "Install-AdAstra.ps1"), "-InstallRoot", str(tmp_path / "r"),
                        "-DryRun", *extra], capture_output=True, text=True, timeout=120, cwd=tmp_path,
                       env={**os.environ, "USERPROFILE": str(tmp_path)})
    name = {"-vb": "-Verbose"}.get(extra[0], extra[0])
    assert r.returncode == 1 and f"unknown option(s) or stray word(s): {name}." in r.stdout, r.stdout + r.stderr
    assert not (tmp_path / "r").exists()


@pytest.mark.parametrize("only,ran", [("reviewconsole", 0), ("atrium", 0), ("workbench", 1)])
def test_only_without_workbench_skips_locutus_capture(tmp_path: Path, monkeypatch, capsys, only: str, ran: int) -> None:
    m = _mod()
    calls = []
    monkeypatch.setattr(m, "locutus_capture", lambda *a, **k: calls.append(a))
    m.main(["--src", str(tmp_path), "--envs", str(tmp_path / "e"), "--only", only, "--dry-run"])
    assert len(calls) == ran, capsys.readouterr().out


def test_the_refusal_lets_every_known_option_through(tmp_path: Path) -> None:
    ps7 = _pwsh()
    if not ps7:
        pytest.skip("needs a pwsh")
    ps = (NESTEGG / "Install-AdAstra.ps1").read_text(encoding="utf-8")
    stub = tmp_path / "head.ps1"  # only the param block and the refusal, then a marker: nothing of the install runs
    stub.write_text(ps[:ps.index("# ---- PowerShell 7 only")] + "Write-Host 'BOUND-OK'\n", encoding="utf-8")
    every = ["-InstallRoot", "r", "-Src", "s", "-Bundle", "b", "-ReadersOn", "x", "-Customized", "-NoDesktop", "-Only", "a,b", "-DryRun"]
    for args in ([], every):
        r = subprocess.run([ps7, "-NoProfile", "-File", str(stub), *args], capture_output=True, text=True, timeout=120,
                           env={**os.environ, "USERPROFILE": str(tmp_path)})
        assert r.returncode == 0 and r.stdout.strip() == "BOUND-OK", r.stdout + r.stderr


def test_windows_never_falls_back_to_a_bare_pwsh(monkeypatch: pytest.MonkeyPatch) -> None:
    """PC-17: these tests ship in the 340 kit, where a bare "pwsh" on PATH is the 7.6.10 MSI. On Windows the helper
    takes only NESTEGG_TEST_PWSH or the pinned path; it never asks PATH."""
    def no_path_lookup(*a, **k):
        raise AssertionError("PATH lookup for pwsh on Windows")
    monkeypatch.delenv("NESTEGG_TEST_PWSH", raising=False)
    monkeypatch.setattr(shutil, "which", no_path_lookup)
    monkeypatch.setattr(os, "name", "nt")
    got = _pwsh()
    monkeypatch.undo()
    assert got in (None, PINNED_PWSH)
    monkeypatch.setenv("NESTEGG_TEST_PWSH", "/x/pwsh")
    assert _pwsh() == "/x/pwsh"
