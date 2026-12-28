"""Pins for tools/nestegg/probe_absent_proof.py: the local smoke bodies, and a child that never reports."""
import hashlib
import importlib.util
import inspect
import subprocess
import sys
from pathlib import Path

PROOF = Path(__file__).resolve().parents[1] / "tools" / "nestegg" / "probe_absent_proof.py"

# A changed smoke body must be re-reviewed (does it still reach the guarded code?) before its hash is updated here.
EXPECTED = {
    "profile_without_anthropic": "2dfaf490e0cfd64b0f0ee131c1dfa037505de428b42ec4ef529e8d51befe7101",
    "recall_verifier": "e70a1ee3d872bcf7addd25cf85be273118499b5c53d1b48003860f17d0b4995c",
    "bridge_recall_scan": "83d2eed2eddefb5c84f3e188f54000c11b27ad7913f55b355beaab7e09e7c055",
    "vote_without_packs": "ec58a1ffd73742c4e3b518011522b3453f0fcd31bb8770653ca772dc9e7c8d51",
    "positional_match_one": "8fcbea02bec8528f3eba962281341c9cf4a62499140b7cd2e811e13831cff67f",
    "stage1_request": "61665673ff1071edba5361fbcb1ee425ba4792e3025429abbda335e5e2409cde",
    "triage_recommend": "7de20b0ab8ca4d9054f129f31c989b96240cc018808ea4d27de381e2be55bb95",
    "observatory_without_sink": "1872dc37591abe510003d839f11764b01a1797b8c7b6a1e00aa3119964b1c6b8",
}


def _load():
    spec = importlib.util.spec_from_file_location("nestegg_absent_proof_pins", PROOF)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_each_local_smoke_body_is_pinned():
    smokes = _load().SMOKES
    assert set(smokes) == set(EXPECTED)
    got = {n: hashlib.sha256(inspect.getsource(f).encode()).hexdigest() for n, f in smokes.items()}
    assert got == EXPECTED


def test_a_child_that_never_reports_fails(monkeypatch):
    proof = _load()
    calls = []

    def silent_child(args, **kwargs):
        calls.append(args)
        return subprocess.CompletedProcess(args, 0, "no mark here\n", "")

    monkeypatch.setattr(proof.subprocess, "run", silent_child)
    ok, what = proof.prove({"part": "p", "module": "m", "entry": [], "smoke": "s"}, Path(sys.executable))
    assert calls, what
    assert ok is False, what
