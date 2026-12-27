"""A failed part costs a re-run of that part only: install_parts names every FAIL and HOLD part on one line with the
exact command, and Install-AdAstra.ps1 -Only passes the names to phase 3 and then runs phase 4 as usual."""
import importlib.util
from pathlib import Path

NESTEGG = Path(__file__).resolve().parents[1] / "tools" / "nestegg"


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
