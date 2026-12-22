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
    assert len(probs) == 1 and "ghost" in probs[0] and line == "PROVED contained files: 1 of 2 in 1 parents (1 unproved)"


def test_zero_contained_files_is_a_failure_not_a_quiet_pass() -> None:
    m = _build()
    probs, line = m.proof_report([], lambda url, dest: (_ for _ in ()).throw(AssertionError("must not download")))
    assert len(probs) == 1 and "no contained files found" in probs[0] and line.endswith("0 of 0 in 0 parents")


def test_zero_total_keeps_every_detail_line_the_old_code_printed(tmp_path) -> None:
    m = _build()
    empty = {"kind": "archive", "in": "m.json", "parent": {"name": "a.tar", "sha256": "0" * 64, "bytes": None, "url": "https://x/a.tar"}, "children": {}}
    old = m.prove_contained([empty], lambda url, dest: (_ for _ in ()).throw(OSError("offline")))
    assert old  # the old code printed a detail line for the unreadable parent
    probs, line = m.proof_report([empty], lambda url, dest: (_ for _ in ()).throw(OSError("offline")))
    assert "no contained files found" in probs[0] and probs[1:] == old and line.endswith("0 of 0 in 0 parents")


def test_a_whole_failed_parent_leaves_every_child_unproved(tmp_path) -> None:
    m = _build()
    files = {f"f{i}": bytes([i]) * 3 for i in range(12)}
    p, sha = _tar(tmp_path, files)
    it = _item(sha, files)
    it["parent"]["sha256"] = "0" * 64  # pin mismatch: nothing inside was examined
    probs, line = m.proof_report([it], lambda url, dest: dest.write_bytes(p.read_bytes()))
    assert probs and line == "PROVED contained files: 0 of 12 in 0 parents (12 unproved)"
    ok = _item(sha, files)
    bad = _item(sha, files)
    bad["parent"]["url"] = None  # no download address at all, and package_url finds none for this name
    bad["parent"]["name"] = "nowhere-0.0.tar"
    probs, line = m.proof_report([ok, bad], lambda url, dest: dest.write_bytes(p.read_bytes()))
    assert line.startswith("PROVED contained files: 12 of 24 in 1 parents")


def test_parents_are_counted_by_distinct_sha(tmp_path) -> None:
    m = _build()
    files = {"a": b"one", "b": b"two"}
    p, sha = _tar(tmp_path, files)
    first = _item(sha, {"a": b"one"})
    second = _item(sha, {"b": b"two"})  # same parent, listed twice (two groups point at one archive)
    probs, line = m.proof_report([first, second], lambda url, dest: dest.write_bytes(p.read_bytes()))
    assert probs == [] and line == "PROVED contained files: 2 of 2 in 1 parents"


def test_distinct_sha_decides_the_parent_count_not_the_name(tmp_path) -> None:
    m = _build()
    p1, s1 = _tar(tmp_path, {"a": b"one"})
    p2 = tmp_path / "b.tar"
    with tarfile.open(p2, "w") as tf:
        ti = tarfile.TarInfo("b")
        ti.size = 3
        tf.addfile(ti, io.BytesIO(b"two"))
    s2 = hashlib.sha256(p2.read_bytes()).hexdigest()
    one, two = _item(s1, {"a": b"one"}), _item(s2, {"b": b"two"})  # same parent NAME (a.tar), different bytes
    srcs = {s1: p1, s2: p2}
    cur = []
    def fetch(url, dest):
        dest.write_bytes(srcs[cur[0]].read_bytes())
    def run(it):
        cur[:] = [it["parent"]["sha256"]]
        return m.prove_contained([it], fetch)
    assert run(one) == [] and run(two) == []
    # both under one report: the fetch must follow each item, so drive proof_report with a per-item fetch
    seq = iter([p1, p2])
    probs, line = m.proof_report([one, two], lambda url, dest: dest.write_bytes(next(seq).read_bytes()))
    assert probs == [] and line == "PROVED contained files: 2 of 2 in 2 parents"


def test_main_really_fails_and_says_why_when_no_contained_files_are_found(monkeypatch, capsys) -> None:
    m = _build()
    item = {"sha256": "1" * 64, "name": "x.bin", "bytes": 1, "url": "https://example.invalid/x.bin"}
    monkeypatch.setattr(m, "model_items", lambda: [item])
    monkeypatch.setattr(m, "contained_items", lambda: [])
    monkeypatch.setattr(m, "release_assets", lambda repo, tag: set())
    monkeypatch.setattr(m.urllib.request, "urlretrieve", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("offline")))
    rc = m.main(["--repo", "o/r", "--kind", "models"])
    out = capsys.readouterr().out
    assert rc == 1
    assert "FAIL  contained file  no contained files found" in out
    assert "SAVED-RELEASE: PROVED contained files: 0 of 0 in 0 parents" in out


def test_the_real_pins_hold_contained_files() -> None:
    m = _build()
    assert sum(len(it["children"]) for it in m.contained_items()) >= 15  # 12 OcrPaddle kept files + 3 rapidocr onnx files
