"""Prove, per (part, module) pair, that a part works without a module the import probe FAILs it for.

Decision 117 A (Jake 12/27 5:00 PM CT). For each pair in probe_absent_pairs.json it runs one child in the
part's OWN environment and checks:
  1. the module is absent there;
  2. the part's own entry module(s) import;
  3. one real smoke call runs, and never tries to import the module.
Where the table gives a "notice", the reduced path is a guarded import instead: the smoke call must try it, carry on,
and SAY so (a logged or printed line holding that text). Anything else is a FAIL naming the pair. A pair with
"no_proof" has no real path that meets this; it is always a FAIL row and says why.

install_parts.py probe() runs a pair's proof only when that module is not installed in that part's environment;
a proven pair prints one INFO row instead of its FAIL. Every other module and part is checked as before.

Use: python probe_absent_proof.py --envs <InstallRoot>\\envs [--part NAME]
     python probe_absent_proof.py --python positional_match=<path to that env's python>
"""
from __future__ import annotations

import argparse
import contextlib
import importlib
import importlib.util
import io
import json
import logging
import os
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
TABLE = HERE / "probe_absent_pairs.json"
MARK = "ABSENT-PROOF-RESULT "
FINAL = "NESTEGG-ABSENT-PROOF"


# ---------------------------------------------------------------- smoke calls (run inside the part's environment)
def _need(ok: bool, what: str) -> None:
    if not ok:
        raise AssertionError(what)


def recall_verifier(tmp: Path) -> str:
    """The LENS-12 recall verifier step: with no ColPali stack it must answer 'not available' and why."""
    os.environ.pop("GATE3_COLPALI_VENV", None)
    from conclave_harness_adapters import pipeline_run
    from conclave_harness_adapters.run_benchmark_entrypoint import _build_colpali_verifier_client

    verifier, reason = pipeline_run.resolve_recall_verifier(tmp, builder=_build_colpali_verifier_client)
    _need(verifier is None and "colpali_engine" in (reason or ""), f"unexpected answer: {verifier!r}, {reason!r}")
    return f"resolve_recall_verifier: {reason}"


def bridge_recall_scan(tmp: Path) -> str:
    """The same step through the Sequoia bridge's own wiring."""
    os.environ.pop("GATE3_COLPALI_VENV", None)
    import pipeline_wiring

    scan = pipeline_wiring.resolve_recall_scan(tmp, env={})
    _need(scan.verifier is None and "colpali_engine" in (scan.unavailable_reason or ""),
          f"unexpected answer: {scan!r}")
    return f"resolve_recall_scan: {scan.unavailable_reason}"


def vote_without_packs(tmp: Path) -> str:
    """One real vote by two readers, with no signed Locutus pack wired."""
    from datetime import datetime, timezone

    from conclave.contracts import Element, ElementKind, LensOutput, PositionFingerprint
    from conclave_lensrunner.api import RunResult
    from conclave_voting.api import VotingEngine
    from conclave_voting.audit import InMemoryAuditWriter

    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    outputs = {}
    for lid in ("lens-a", "lens-b"):
        el = Element(element_id=f"{lid}-0", kind=ElementKind.PARAGRAPH, source_page=1, text="synthetic line",
                     source_position=PositionFingerprint(relative_position=0.5, content_fingerprint="synthetic line"),
                     self_confidence=0.9, structured={"claim_class": "contextual"}, decision_trace=[])
        outputs[lid] = LensOutput(lens_id=lid, lens_version="1", run_id="proof", page_range=(1, 1), produced_at=now,
                                  source_path="synthetic.pdf", source_sha256="0" * 64, source_size_bytes=1,
                                  elements=[el], status="success", self_confidence_overall=0.9, duration_seconds=0.1)
    run = RunResult(run_id="proof", source_sha256="0" * 64, page_range=(1, 1), started_at=now, completed_at=now,
                    isolation_mode="process", lens_outputs=outputs, cache_stats={}, n_lenses_succeeded=2,
                    n_lenses_degraded=0, n_lenses_skipped=0, n_lenses_errored=0, n_lenses_timed_out=0,
                    total_wallclock_seconds=1.0, total_api_cost_usd=0.0, total_tokens_consumed=0,
                    blindness_verified=True)
    report = VotingEngine(audit_writer=InMemoryAuditWriter()).vote(run)
    _need(len(report.vote_records) == 1, f"expected 1 vote record, got {len(report.vote_records)}")
    return f"VotingEngine.vote: 1 record ({report.vote_records[0].decision_rule_fired})"


def positional_match_one(tmp: Path) -> str:
    from conclave_positional_match import PositionalMatchVerifier

    signal = PositionalMatchVerifier().match("16", "no anchors here", {"elements": []})
    _need(signal.matched is False, f"an empty extraction matched: {signal!r}")
    return "PositionalMatchVerifier.match: deferred an empty extraction"


def stage1_request(tmp: Path) -> str:
    """Profile a one-page PDF (no model call) and build the Stage-2 request from it."""
    import pypdfium2 as pdfium
    from conclave_profiler.api import DocumentProfiler, ProfilerConfig
    from conclave_stage1_triage import assemble_source, build_run_request, sha256_of_file

    path = tmp / "one_page.pdf"
    doc = pdfium.PdfDocument.new()
    doc.new_page(612, 792)
    doc.save(str(path))
    doc.close()
    profile = DocumentProfiler(ProfilerConfig(allow_titlepage_vlm=False)).profile(path)
    source = assemble_source(path, expected_sha256=sha256_of_file(path))
    request = build_run_request(profile, source, budget_usd=0.0)
    _need(bool(request.lens_ids), "the request names no reader")
    return f"build_run_request: {len(request.lens_ids)} readers"


def triage_recommend(tmp: Path) -> str:
    """A recommendation from a real, empty, read-only Observatory db."""
    from datetime import datetime, timezone

    from conclave_bridge.upstream import DocumentProfile
    from conclave_observatory.storage import ensure_schema
    from conclave_observatory_triage import make_triage_client

    db = tmp / "observatory.db"
    ensure_schema(db, now=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")).close()
    client = make_triage_client(db)
    _need(type(client).__name__ == "ObservatoryTriageAdapter", f"not the db-backed client: {type(client).__name__}")
    profile = DocumentProfile(source_sha256="0" * 64, assessment_family="wais", assessment_family_confidence=0.9,
                              publisher="pearson", layout_family="single_column", scan_quality="born_digital",
                              text_layer_coverage=0.99, page_count=10, estimated_table_count=0,
                              estimated_figure_count=1)
    rec = client.recommend_preset(profile, budget_usd=None, target_accuracy=0.995)
    _need(bool(rec.lens_ids), "the recommendation names no reader")
    _need("FALLBACK/NEUTRAL" not in rec.rationale, f"the db read failed and fell back: {rec.rationale}")
    client._client.close()
    return f"recommend_preset: {rec.preset_name}, {len(rec.lens_ids)} readers"


def observatory_without_sink(tmp: Path) -> str:
    from conclave_bridge.audit import InMemoryAuditWriter
    from curatorplug_conclave.wiring import probe_observatory_db

    probe_observatory_db(InMemoryAuditWriter(), tmp / "absent.db")
    return "probe_observatory_db returned"


def profile_without_anthropic(tmp: Path) -> str:
    """The profiler's title-page step, allowed to call a model, with no anthropic package to call it with."""
    from conclave_profiler.api import ProfilerConfig
    from conclave_profiler.vlm import run_layer4

    os.environ["ANTHROPIC_API_KEY"] = "placeholder-not-a-key"  # without one the step returns before the import
    result = run_layer4(tmp / "page.pdf", page1_text="", config=ProfilerConfig(allow_titlepage_vlm=True))
    _need(result.used_vlm is False and result.error_token == "vlm_unavailable",
          f"unexpected answer: {result.error_token!r}")
    return "run_layer4: vlm_unavailable"


SMOKES = {f.__name__: f for f in (profile_without_anthropic, recall_verifier, bridge_recall_scan, vote_without_packs, positional_match_one,
                                  stage1_request, triage_recommend, observatory_without_sink)}


# ---------------------------------------------------------------- the child
class _Watch:
    """A meta-path finder that finds nothing and notes who tried to import ``name``. A bare find_spec() availability
    check is not an import and is not noted."""

    def __init__(self, name: str) -> None:
        self.name, self.attempts = name, []

    def find_spec(self, fullname, path=None, target=None):
        if fullname.split(".")[0] != self.name:
            return None
        f, caller = sys._getframe(1), ""
        while f is not None:
            file = f.f_code.co_filename
            if f.f_code.co_name == "find_spec" and "importlib" in file and "util" in file:
                return None
            if not caller and "importlib" not in file:
                caller = f"{file}:{f.f_lineno}"
            f = f.f_back
        self.attempts.append(caller or "unknown caller")
        return None


class _Lines(logging.Handler):
    def __init__(self) -> None:
        super().__init__(logging.INFO)
        self.lines: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.lines.append(f"{record.levelname} {record.getMessage()}")


def check_pair(pair: dict, tmp: Path) -> tuple[bool, str]:
    """The three checks, in this interpreter. Returns (passed, what happened)."""
    mod = pair["module"]
    if importlib.util.find_spec(mod) is not None:
        return False, f"absent check: {mod} is installed here, so nothing was proven about working without it"
    watch, logs, printed = _Watch(mod), _Lines(), io.StringIO()
    root = logging.getLogger()
    old_level = root.level
    sys.meta_path.insert(0, watch)
    root.addHandler(logs)
    root.setLevel(logging.INFO)
    stage = "entry point"
    try:
        with contextlib.redirect_stdout(printed), contextlib.redirect_stderr(printed):
            for entry in pair["entry"]:
                stage = f"entry point {entry}"
                importlib.import_module(entry)
            name = pair["smoke"]
            stage = f"smoke call {name}"
            if ":" in name:
                module, _, fn = name.partition(":")
                smoke = getattr(importlib.import_module(module), fn)
            else:
                smoke = SMOKES[name]
            did = smoke(tmp)
    except BaseException as e:
        return False, f"{stage}: {type(e).__name__}: {e}"[:300]
    finally:
        sys.meta_path.remove(watch)
        root.removeHandler(logs)
        root.setLevel(old_level)
    notice = pair.get("notice")
    if not notice:
        if watch.attempts:
            return False, f"{stage}: tried to import {mod} at {watch.attempts[0]}"
        return True, f"{mod} absent; {', '.join(pair['entry'])} imports; {did}; no import of {mod} tried"
    if not watch.attempts:
        return False, f"{stage}: never reached the guarded import of {mod}"
    said = [ln for ln in logs.lines + printed.getvalue().splitlines() if notice in ln]
    if not said:
        return False, f"skip notice after {stage}: SILENT, {mod} was skipped and no logged or printed line says {notice!r}"
    return True, f"{mod} absent; {', '.join(pair['entry'])} imports; {did}; it says: {said[0][:160]}"


def _child(spec: str) -> int:
    pair = json.loads(spec)
    sys.path[:0] = pair.get("paths", [])
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        ok, what = check_pair(pair, Path(tmp))
    print(MARK + json.dumps({"ok": ok, "what": what}))
    return 0


# ---------------------------------------------------------------- the parent
def child_environment() -> dict[str, str]:
    """The installer's allow-list for a child that needs no network and no credential."""
    spec = importlib.util.spec_from_file_location("nestegg_child_env", HERE / "child_env.py")
    ce = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ce)
    return ce.child_env("local")


def allowed(part: str, table: Path = TABLE) -> dict[str, dict]:
    """The listed pairs of one part, by module name."""
    return {p["module"]: p for p in json.loads(table.read_text(encoding="utf-8"))["pairs"] if p["part"] == part}


def env_python(envs: Path, part: str) -> Path | None:
    for cand in (envs / part / "Scripts" / "python.exe", envs / part / "bin" / "python"):
        if cand.is_file():
            return cand
    return None


def prove(pair: dict, python: Path | None, timeout: int = 600) -> tuple[bool, str]:
    if pair.get("no_proof"):
        return False, f"NO PROOF POSSIBLE: {pair['no_proof']}"
    if python is None or not Path(python).is_file():
        return False, f"no environment interpreter for this part ({python})"
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as cwd:
        try:
            r = subprocess.run([str(python), "-I", str(Path(__file__).resolve()), "--child", json.dumps(pair)],
                               cwd=cwd, env=child_environment(), capture_output=True, text=True,
                               errors="replace", timeout=timeout)
        except (OSError, subprocess.TimeoutExpired) as e:
            return False, f"the proof did not run: {type(e).__name__}"
    for line in reversed(r.stdout.splitlines()):
        if line.startswith(MARK):
            got = json.loads(line[len(MARK):])
            return got["ok"] is True and r.returncode == 0, got["what"]
    return False, f"the proof did not finish (exit {r.returncode}): {(r.stderr or r.stdout)[-200:]}"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--envs", type=Path, help="the install's envs folder")
    ap.add_argument("--python", action="append", default=[], metavar="PART=PATH", help="one part's interpreter")
    ap.add_argument("--part", action="append", default=[], help="prove only this part (repeatable)")
    ap.add_argument("--table", type=Path, default=TABLE)
    ap.add_argument("--child", help=argparse.SUPPRESS)
    a = ap.parse_args(argv)
    if a.child:
        return _child(a.child)
    pairs = json.loads(a.table.read_text(encoding="utf-8"))["pairs"]
    named = dict(p.split("=", 1) for p in a.python)
    unknown = sorted((set(a.part) | set(named)) - {p["part"] for p in pairs})
    if a.part:
        pairs = [p for p in pairs if p["part"] in a.part]
    failed = 0
    for pair in pairs:
        part = pair["part"]
        python = Path(named[part]) if part in named else env_python(a.envs, part) if a.envs else None
        ok, what = prove(pair, python)
        failed += not ok
        print(f"{'PASS' if ok else 'FAIL'}  {part} {pair['module']}: {what}")
    for part in unknown:
        failed += 1
        print(f"FAIL  {part}: no such part in {a.table.name}")
    if not pairs and not failed:
        failed = 1
        print(f"FAIL  {a.table.name}: no pair to prove")
    print(f"{FINAL}: FAIL {failed}" if failed else f"{FINAL}: PASS {len(pairs)}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
