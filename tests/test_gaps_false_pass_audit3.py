"""False-pass audit 2026-12-22 (round 3): the Doctor must not print PASS for a check that examined nothing."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

NESTEGG = Path(__file__).resolve().parents[1] / "tools" / "nestegg"


def _mod():
    spec = importlib.util.spec_from_file_location("nestegg_install_finish_audit3", NESTEGG / "install_finish.py")
    m = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = m
    spec.loader.exec_module(m)
    return m


def test_reader_record_with_no_reader_installed_is_not_a_pass(tmp_path: Path) -> None:
    m = _mod()
    lay = m.Layout(tmp_path / "AdAstra")
    mod_path = lay.src / "Conclave" / "conclave_infra_lensrunner" / "src" / "conclave_lensrunner" / "reader_envs.py"
    mod_path.parent.mkdir(parents=True)
    mod_path.write_text("class _R:\n    entries = ()\n    def installed_lens_ids(self):\n        return ()\n"
                        "def load_reader_envs(p):\n    return _R()\n", encoding="utf-8")
    lay.envs.mkdir(parents=True)
    (lay.envs / "reader_envs.json").write_text("{}", encoding="utf-8")
    rep = m.ip.Report()
    m.doctor_reader_record(rep, lay)
    assert rep.passes == 0 and rep.holds == 1


def _load(name: str, rel: str):
    spec = importlib.util.spec_from_file_location(name, NESTEGG / rel)
    m = importlib.util.module_from_spec(spec)
    sys.modules[name] = m
    spec.loader.exec_module(m)
    return m


def test_harvest_hashes_with_no_lists_is_not_a_pass(tmp_path: Path, monkeypatch, capsys) -> None:
    m = _load("harvest_hashes_audit3", "platform/harvest_hashes.py")
    (tmp_path / "lists").mkdir()
    monkeypatch.setattr(sys, "argv", ["harvest_hashes.py", "--lists", str(tmp_path / "lists"), "--platform", "win_amd64",
                                      "--out", str(tmp_path / "out")])
    rc = m.main()
    out = capsys.readouterr().out
    assert rc != 0 and "PASS" not in out


def test_resolve_torch_candidates_with_no_matching_lists_is_not_a_pass(tmp_path: Path, monkeypatch, capsys) -> None:
    m = _load("resolve_torch_audit3", "locks/candidates/resolve_torch_candidates.py")
    (tmp_path / "lists").mkdir()
    monkeypatch.setattr(m, "LISTS", tmp_path / "lists")
    monkeypatch.setattr(m, "OUT", tmp_path / "out")
    monkeypatch.setattr(m, "HERE", tmp_path)
    rc = m.main()
    out = capsys.readouterr().out
    assert rc != 0 and "PASS" not in out


def test_the_windows_proof_last_line_names_what_it_skipped(tmp_path: Path, capsys) -> None:
    m = _load("ci_windows_proof_audit3", "ci_windows_proof.py")
    m.main(["--work", str(tmp_path / "w")])
    out = capsys.readouterr().out
    skipped = [ln for ln in out.splitlines() if ln.startswith("SKIP ")]
    last = out.strip().splitlines()[-1]
    if skipped:  # off Windows (or without --other-drive) some proofs did not run: the last line must say so
        assert last.startswith("NESTEGG-WINPROOF: PASS ") and f"{len(skipped)} SKIPPED" in last
