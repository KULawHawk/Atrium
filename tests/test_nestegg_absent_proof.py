"""tools/nestegg/probe_absent_proof.py: the per (part, module) "works without it" proof, run on fake parts.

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


def test_the_table_holds_exactly_the_pairs_that_failed_on_340():
    pairs = json.loads((NESTEGG / "probe_absent_pairs.json").read_text(encoding="utf-8"))["pairs"]
    want = {(p, m) for p in ("contracts", "e2e_regression", "sequoia_bridge") for m in ("colpali_engine", "peft")}
    want |= {("positional_match", m) for m in ("conclave_locutus_pack", "locutus", "torch")}
    want |= {("stage1_triage", m) for m in ("anthropic", "torch")}
    want |= {("observatory_triage", m) for m in ("conclave_locutus_pack", "conclave_observatory_sink", "torch")}
    assert sorted((p["part"], p["module"]) for p in pairs) == sorted(want)
    for p in pairs:
        assert p["entry"] and p["lazy"] and p["smoke"] in pap.SMOKES, p
        if p["module"] == "conclave_observatory_sink":
            assert p.get("notice") or p.get("no_proof"), p
        if p["module"] == "anthropic":
            assert p.get("notice") or p.get("no_proof"), p


def test_the_proof_is_not_wired_into_the_installer():
    # Decision 117 is open: nothing may change what the import probe FAILs.
    for name in ("install_parts.py", "parts.json", "Install-AdAstra.ps1", "Install-AdAstra.sh"):
        assert "probe_absent" not in (NESTEGG / name).read_text(encoding="utf-8"), name
