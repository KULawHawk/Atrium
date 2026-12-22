"""resolve_torch_candidates printed `TORCH-CANDIDATES: PASS 0 of 0 lists resolved` (rc 0) when no list pinned the old torch,
so a bumped FROM_TORCH constant or an emptied lists folder looked like success while nothing was resolved."""
import importlib.util
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "tools" / "nestegg" / "locks" / "candidates" / "resolve_torch_candidates.py"


def _load():
    spec = importlib.util.spec_from_file_location("rtc_zero", SRC)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def test_no_list_at_the_old_torch_is_a_fail_not_a_pass(tmp_path, capsys):
    m = _load()
    m.LISTS, m.OUT, m.HERE = tmp_path, tmp_path / "out", tmp_path
    rc = m.main()
    out = capsys.readouterr().out
    assert rc == 1 and "TORCH-CANDIDATES: FAIL" in out and "PASS" not in out


def test_a_list_that_pins_a_different_torch_is_skipped_so_still_a_fail(tmp_path, capsys):
    m = _load()
    (tmp_path / "other.txt").write_text("torch==9.9.9\n", encoding="utf-8")
    m.LISTS, m.OUT, m.HERE = tmp_path, tmp_path / "out", tmp_path
    assert m.main() == 1
    assert "TORCH-CANDIDATES: PASS" not in capsys.readouterr().out
