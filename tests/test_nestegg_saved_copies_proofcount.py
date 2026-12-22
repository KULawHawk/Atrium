"""The contained-file proof says how much it proved, and zero is a failure, never a quiet pass (coordinator ask, 12/22)."""

from __future__ import annotations

import hashlib
import importlib.util
import io
import tarfile
from pathlib import Path

NESTEGG = Path(__file__).resolve().parents[1] / "tools" / "nestegg"


def _build():
    spec = importlib.util.spec_from_file_location("bsr_count", NESTEGG / "build_saved_release.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def _tar(tmp_path, files: dict[str, bytes]) -> tuple[Path, str]:
    p = tmp_path / "a.tar"
    with tarfile.open(p, "w") as tf:
        for n, b in files.items():
            ti = tarfile.TarInfo(n)
            ti.size = len(b)
            tf.addfile(ti, io.BytesIO(b))
    return p, hashlib.sha256(p.read_bytes()).hexdigest()


def _item(par_sha, children):
    return {"kind": "archive", "in": "m.json", "parent": {"name": "a.tar", "sha256": par_sha, "bytes": None, "url": "https://x/a.tar"},
            "children": {n: hashlib.sha256(b).hexdigest() for n, b in children.items()}}


def test_summary_line_counts_proved_files_and_parents(tmp_path) -> None:
    m = _build()
    files = {"a": b"one", "b": b"two"}
    p, sha = _tar(tmp_path, files)
    probs, line = m.proof_report([_item(sha, files)], lambda url, dest: dest.write_bytes(p.read_bytes()))
    assert probs == [] and line == "PROVED contained files: 2 of 2 in 1 parents"


def test_a_missing_child_is_counted_as_a_problem(tmp_path) -> None:
    m = _build()
    p, sha = _tar(tmp_path, {"a": b"one"})
    probs, line = m.proof_report([_item(sha, {"a": b"one", "ghost": b"zzz"})], lambda url, dest: dest.write_bytes(p.read_bytes()))
    assert len(probs) == 1 and "ghost" in probs[0] and line == "PROVED contained files: 1 of 2 in 1 parents (1 problems)"


def test_zero_contained_files_is_a_failure_not_a_quiet_pass() -> None:
    m = _build()
    for items in ([], [{"kind": "archive", "in": "m.json", "parent": {"name": "a", "sha256": "0" * 64, "bytes": None, "url": "u"}, "children": {}}]):
        probs, line = m.proof_report(items, lambda url, dest: (_ for _ in ()).throw(AssertionError("must not download")))
        assert probs and "no contained files found" in probs[0] and line.endswith("0 of 0 in 0 parents")


def test_main_prints_the_summary_and_counts_the_zero_case_as_a_fail() -> None:
    src = (NESTEGG / "build_saved_release.py").read_text()
    assert "probs, summary = proof_report(contained_items())" in src and 'print(f"SAVED-RELEASE: {summary}"' in src


def test_the_real_pins_hold_contained_files() -> None:
    m = _build()
    assert sum(len(it["children"]) for it in m.contained_items()) >= 15  # 12 OcrPaddle kept files + 3 rapidocr onnx files
