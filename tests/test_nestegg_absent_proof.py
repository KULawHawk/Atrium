"""tools/nestegg/probe_absent_proof.py: the per (part, module) "works without it" proof, run on fake parts, and
its wiring into install_parts.probe() (Decision 117 A).

No Conclave install is needed: each fake part is a few files in tmp_path, run in a real child interpreter."""
from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

NESTEGG = Path(__file__).resolve().parents[1] / "tools" / "nestegg"
_spec = importlib.util.spec_from_file_location("probe_absent_proof", NESTEGG / "probe_absent_proof.py")
pap = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(pap)

DEP = "zz_absent_dep"  # installed nowhere

LAZY = f"""
def plain():
    return "plain path"

def heavy():
    import {DEP}
"""
SMOKE = f"""
import importlib.util, logging
import fake_part

def plain(tmp):
    return fake_part.plain()

def swallows(tmp):
    try:
        fake_part.heavy()
    except ImportError:
        pass
    return "carried on"

def says(tmp):
    swallows(tmp)
    logging.getLogger("fake").warning("running without {DEP}")
    return "carried on"

def prints(tmp):
    swallows(tmp)
    print("running without {DEP}")
    return "carried on"

def only_asks(tmp):
    assert importlib.util.find_spec("{DEP}") is None
    return "asked"

def reaches(tmp):
    fake_part.heavy()

def broken(tmp):
    raise RuntimeError("smoke broke")
"""


@pytest.fixture
def fake(tmp_path: Path):
    (tmp_path / "fake_part.py").write_text(LAZY, encoding="utf-8")
    (tmp_path / "fake_smoke.py").write_text(SMOKE, encoding="utf-8")

    def run(smoke: str, *, entry: str = "fake_part", module: str = DEP, **extra) -> tuple[bool, str]:
        pair = {"part": "fake", "module": module, "entry": [entry], "smoke": f"fake_smoke:{smoke}",
                "paths": [str(tmp_path)], **extra}
        return pap.prove(pair, Path(sys.executable), timeout=60)

    run.dir = tmp_path
    return run


def test_a_path_that_never_needs_the_module_passes(fake):
    ok, what = fake("plain")
    assert ok, what
    assert "plain path" in what and f"no import of {DEP} tried" in what


def test_negative_control_an_entry_point_that_imports_it_at_top_level_fails(fake):
    (fake.dir / "eager_part.py").write_text(f"import {DEP}\n", encoding="utf-8")
    ok, what = fake("plain", entry="eager_part")
    assert not ok
    assert "entry point eager_part" in what and "ModuleNotFoundError" in what


def test_an_entry_point_that_hides_a_top_level_import_fails(fake):
    (fake.dir / "hiding_part.py").write_text(f"try:\n    import {DEP}\nexcept ImportError:\n    pass\n",
                                             encoding="utf-8")
    ok, what = fake("plain", entry="hiding_part")
    assert not ok
    assert f"tried to import {DEP}" in what and "hiding_part.py:2" in what


def test_a_smoke_call_that_reaches_the_import_fails_even_when_it_is_swallowed(fake):
    ok, what = fake("swallows")
    assert not ok and f"tried to import {DEP}" in what and "fake_part.py" in what


def test_a_smoke_call_that_needs_it_fails(fake):
    ok, what = fake("reaches")
    assert not ok and "smoke call fake_smoke:reaches" in what


def test_a_failing_smoke_call_fails(fake):
    ok, what = fake("broken")
    assert not ok and "smoke broke" in what


def test_asking_whether_it_is_there_is_not_an_import(fake):
    ok, what = fake("only_asks")
    assert ok, what


def test_an_installed_module_proves_nothing(fake):
    ok, what = fake("plain", module="json")
    assert not ok and "is installed here" in what


@pytest.mark.parametrize("smoke", ["says", "prints"])
def test_a_reduced_path_that_says_so_passes(fake, smoke):
    ok, what = fake(smoke, notice=DEP)
    assert ok, what
    assert f"running without {DEP}" in what


def test_a_silent_reduced_path_fails(fake):
    ok, what = fake("swallows", notice=DEP)
    assert not ok and "SILENT" in what


def test_a_notice_pair_whose_smoke_never_reaches_the_import_fails(fake):
    ok, what = fake("plain", notice=DEP)
    assert not ok and "never reached" in what


def test_no_proof_and_no_interpreter_are_fails():
    assert pap.prove({"no_proof": "no such path (x.py:1)"}, Path(sys.executable)) == (
        False, "NO PROOF POSSIBLE: no such path (x.py:1)")
    ok, what = pap.prove({}, None)
    assert not ok and "no environment interpreter" in what


def _table(tmp_path: Path, pairs: list[dict]) -> str:
    path = tmp_path / "pairs.json"
    path.write_text(json.dumps({"pairs": pairs}), encoding="utf-8")
    return str(path)


def test_one_row_per_pair_and_the_final_line(fake, capsys):
    good = {"part": "a", "module": DEP, "entry": ["fake_part"], "smoke": "fake_smoke:plain", "paths": [str(fake.dir)]}
    bad = {**good, "part": "b", "smoke": "fake_smoke:swallows"}
    py = ["--python", f"a={sys.executable}", "--python", f"b={sys.executable}"]
    assert pap.main(["--table", _table(fake.dir, [good, bad]), *py]) == 1
    out = capsys.readouterr().out.splitlines()
    assert out[0].startswith(f"PASS  a {DEP}:") and out[1].startswith(f"FAIL  b {DEP}:")
    assert out[-1] == "NESTEGG-ABSENT-PROOF: FAIL 1"
    assert pap.main(["--table", _table(fake.dir, [good]), "--python", f"a={sys.executable}"]) == 0
    assert capsys.readouterr().out.splitlines()[-1] == "NESTEGG-ABSENT-PROOF: PASS 1"


def test_nothing_examined_is_a_fail(tmp_path, capsys):
    assert pap.main(["--table", _table(tmp_path, [])]) == 1
    assert capsys.readouterr().out.splitlines()[-1] == "NESTEGG-ABSENT-PROOF: FAIL 1"
    assert pap.main(["--table", _table(tmp_path, []), "--part", "nope"]) == 1
    assert "no such part" in capsys.readouterr().out


# Decision 117 A (Jake 12/27 5:00 PM CT). Changing this list needs a new decision.
_PM = ["conclave_positional_match", "conclave_voting.api"]
_OT = "conclave_observatory_triage"
_CONTRACTS = (["conclave.contracts", "conclave_harness_adapters"], "recall_verifier", None)
_E2E = (["conclave_e2e_regression.pipeline", "conclave_e2e_regression.cases"], "recall_verifier", None)
_BRIDGE = (["conclave_to_sequoia", "pipeline_wiring"], "bridge_recall_scan", None)
ALLOWED = {
    **{("contracts", m): _CONTRACTS for m in ("colpali_engine", "peft")},
    **{("e2e_regression", m): _E2E for m in ("colpali_engine", "peft")},
    **{("sequoia_bridge", m): _BRIDGE for m in ("colpali_engine", "peft")},
    ("positional_match", "conclave_locutus_pack"): (_PM, "vote_without_packs", None),
    ("positional_match", "locutus"): (_PM, "vote_without_packs", None),
    ("positional_match", "torch"): (_PM, "positional_match_one", None),
    ("observatory_triage", "conclave_locutus_pack"): ([_OT, "conclave_voting.api"], "vote_without_packs", None),
    ("observatory_triage", "conclave_observatory_sink"): (
        [_OT, "curatorplug_conclave.wiring"], "observatory_without_sink", "conclave_observatory_sink"),
    ("observatory_triage", "torch"): ([_OT], "triage_recommend", None),
    ("stage1_triage", "torch"): (["conclave_stage1_triage"], "stage1_request", None),
    ("stage1_triage", "anthropic"): (["conclave_stage1_triage"], "profile_without_anthropic", "anthropic"),
}


def _pairs() -> list[dict]:
    return json.loads((NESTEGG / "probe_absent_pairs.json").read_text(encoding="utf-8"))["pairs"]


def test_the_list_is_exactly_the_14_pairs_jake_approved():
    got = {(p["part"], p["module"]): (p["entry"], p["smoke"], p.get("notice")) for p in _pairs()}
    assert len(ALLOWED) == 14 and len(_pairs()) == 14 and got == ALLOWED
    assert all(p["smoke"] in pap.SMOKES and p["lazy"] and "no_proof" not in p for p in _pairs())
    assert "Decision 117 A (Jake 12/27 5:00 PM CT)" in (NESTEGG / "probe_absent_pairs.json").read_text(encoding="utf-8")


# ---- stage1_triage x anthropic: FAILs until a pinned Conclave prints the skip notice -------------------------------
def _fake_profiler(root: Path, says: str) -> None:
    """The shape of conclave_profiler.vlm.py:545-555 and :242-247 at pin 1c4b5622; ``says`` is what it logs."""
    pkg = root / "conclave_profiler"
    pkg.mkdir()
    (root / "conclave_stage1_triage.py").write_text("", encoding="utf-8")
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    (pkg / "api.py").write_text("class ProfilerConfig:\n    def __init__(self, **kw): pass\n", encoding="utf-8")
    (pkg / "vlm.py").write_text(f"""
import logging, os
from types import SimpleNamespace

def run_layer4(path, *, page1_text, config):
    if os.environ.get("ANTHROPIC_API_KEY"):
        try:
            import anthropic
        except ImportError:
            {says}
    return SimpleNamespace(used_vlm=False, error_token="vlm_unavailable")
""", encoding="utf-8")


def _anthropic_pair(root: Path) -> dict:
    return {**next(p for p in _pairs() if p["module"] == "anthropic"), "paths": [str(root)]}


@pytest.mark.skipif(importlib.util.find_spec("anthropic") is not None, reason="anthropic is installed here")
def test_stage1_anthropic_fails_today_because_the_skip_is_silent(tmp_path):
    _fake_profiler(tmp_path, "pass")
    ok, what = pap.prove(_anthropic_pair(tmp_path), Path(sys.executable), timeout=60)
    assert not ok and "SILENT" in what and "profile_without_anthropic" in what, what


@pytest.mark.skipif(importlib.util.find_spec("anthropic") is not None, reason="anthropic is installed here")
def test_stage1_anthropic_passes_once_the_skip_is_said(tmp_path):
    _fake_profiler(tmp_path, 'logging.getLogger("p").warning("anthropic is not installed; title page not read")')
    ok, what = pap.prove(_anthropic_pair(tmp_path), Path(sys.executable), timeout=60)
    assert ok, what


# ---- the wiring into install_parts.probe() ------------------------------------------------------------------------
def _installer():
    spec = importlib.util.spec_from_file_location("ip_absent", NESTEGG / "install_parts.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def _missing(*mods: str) -> dict[str, str]:
    return {m: f"ModuleNotFoundError: No module named '{m}'" for m in mods}


def _probe(monkeypatch, tmp_path: Path, part: str, bad: dict[str, str], answer=(True, "ok")):
    """install_parts.probe() with the import probe's answer and the proof's answer given."""
    import subprocess
    m = _installer()
    asked = []
    monkeypatch.setattr(m, "closure", lambda repo, roots: ["-e", str(repo / "spoke")])
    monkeypatch.setattr(m, "scan_imports", lambda *a: (["pkg"], sorted(bad)))
    monkeypatch.setattr(m.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 0, json.dumps(bad), ""))
    monkeypatch.setattr(m.pap, "prove", lambda pair, py: (asked.append((pair["part"], pair["module"])), answer)[1])
    rep = m.Report()
    m.probe(rep, {"name": part, "roots": ["spoke"]}, tmp_path, Path("py"), set(), tmp_path / "log")
    return rep, asked


def test_a_proven_pair_passes_with_one_info_row(monkeypatch, tmp_path, capsys):
    rep, asked = _probe(monkeypatch, tmp_path, "contracts", _missing("colpali_engine", "peft"))
    out = capsys.readouterr().out
    assert rep.fails == 0 and asked == [("contracts", "colpali_engine"), ("contracts", "peft")]
    for mod in ("colpali_engine", "peft"):
        assert out.count(f"contracts: {mod} not installed, proven not needed (recall_verifier)") == 1
    assert "PASS  contracts load check" in out and "1 packages and 0 outside modules import" in out


def test_a_failed_proof_is_a_fail_row_naming_part_module_and_step(monkeypatch, tmp_path, capsys):
    rep, _ = _probe(monkeypatch, tmp_path, "positional_match", _missing("torch"),
                    (False, "smoke call positional_match_one: RuntimeError: boom"))
    out = capsys.readouterr().out
    assert rep.fails == 1 and "PASS" not in out and "proven not needed" not in out
    assert ("FAIL  positional_match import        torch: not installed, and not proven unneeded: "
            "smoke call positional_match_one: RuntimeError: boom") in out


def test_the_real_proof_runs_and_fails_where_the_part_is_not_installed(monkeypatch, tmp_path, capsys):
    import subprocess
    if importlib.util.find_spec("torch") is not None:
        pytest.skip("torch is installed here")
    m = _installer()
    real = subprocess.run
    monkeypatch.setattr(m, "closure", lambda repo, roots: ["-e", str(repo / "spoke")])
    monkeypatch.setattr(m, "scan_imports", lambda *a: ([], ["torch"]))
    rep = m.Report()
    monkeypatch.setattr(m.subprocess, "run", real)
    m.probe(rep, {"name": "positional_match", "roots": ["spoke"]}, tmp_path, Path(sys.executable), set(), tmp_path / "l")
    out = capsys.readouterr().out
    assert rep.fails == 1 and "not proven unneeded: entry point conclave_positional_match" in out, out


def test_an_unlisted_module_on_a_listed_part_still_fails(monkeypatch, tmp_path, capsys):
    rep, asked = _probe(monkeypatch, tmp_path, "contracts", _missing("colpali_engine", "requests"))
    out = capsys.readouterr().out
    assert rep.fails == 1 and asked == [("contracts", "colpali_engine")]
    assert "FAIL  contracts import" in out and "requests: ModuleNotFoundError: No module named 'requests'" in out
    assert "PASS" not in out


@pytest.mark.parametrize("part,mod", [("harness_adapters", "locutus"), ("contracts", "torch"),
                                      ("sequoia_bridge", "anthropic"), ("launcher", "peft")])
def test_a_listed_module_on_an_unlisted_part_still_fails(monkeypatch, tmp_path, capsys, part, mod):
    rep, asked = _probe(monkeypatch, tmp_path, part, _missing(mod))
    out = capsys.readouterr().out
    assert rep.fails == 1 and asked == [] and f"{mod}: ModuleNotFoundError" in out and "proven" not in out


def test_a_listed_module_that_is_present_gets_the_normal_check_only(monkeypatch, tmp_path, capsys):
    rep, asked = _probe(monkeypatch, tmp_path, "contracts", {"peft": "ImportError: DLL load failed"})
    out = capsys.readouterr().out
    assert rep.fails == 1 and asked == [] and "peft: ImportError: DLL load failed" in out
    rep, asked = _probe(monkeypatch, tmp_path, "contracts", {})
    assert rep.fails == 0 and asked == [] and "proven" not in capsys.readouterr().out
