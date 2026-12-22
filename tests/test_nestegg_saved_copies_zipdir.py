"""A directory member of a wheel is not a file: its empty hash must never count as a file 'inside' (R2f survivor, 12/22)."""

from __future__ import annotations

import hashlib
import importlib.util
import shutil
import zipfile
from pathlib import Path

NESTEGG = Path(__file__).resolve().parents[1] / "tools" / "nestegg"


def _build():
    spec = importlib.util.spec_from_file_location("bsr_zipdir", NESTEGG / "build_saved_release.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def test_a_wheel_directory_member_does_not_prove_an_empty_file_is_inside(tmp_path) -> None:
    m = _build()
    wp = tmp_path / "w.whl"
    body = b"real"
    with zipfile.ZipFile(wp, "w") as zf:
        zf.writestr("pkg/", b"")  # an explicit directory entry
        zf.writestr("pkg/models/a.bin", body)
    psha = hashlib.sha256(wp.read_bytes()).hexdigest()
    empty = hashlib.sha256(b"").hexdigest()
    def item(children):
        return {"kind": "wheel", "in": "x.json", "parent": {"name": "w.whl", "sha256": psha, "bytes": None, "url": "https://example.invalid/w.whl"}, "children": children}
    fetch = lambda url, dest: shutil.copy(wp, dest)
    assert m.prove_contained([item({"a.bin": hashlib.sha256(body).hexdigest()})], fetch) == []  # a real file is found
    probs = m.prove_contained([item({"empty.bin": empty})], fetch)  # the directory entry must not stand in for it
    assert any("empty.bin" in p and "is not inside" in p for p in probs)
