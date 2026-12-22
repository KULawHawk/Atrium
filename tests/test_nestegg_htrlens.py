"""Guards for tools/nestegg/htrlens_models.py (Jake 11/21: every install includes the
HtrLens model files; a missing or changed file fails loudly, never silently)."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import re
from pathlib import Path

NESTEGG = Path(__file__).resolve().parents[1] / "tools" / "nestegg"
SCRIPT = NESTEGG / "htrlens_models.py"
MANIFEST = NESTEGG / "htrlens_models.json"


def _mod():
    spec = importlib.util.spec_from_file_location("htrlens_models", SCRIPT)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def test_manifest_pins_are_well_formed() -> None:
    man = json.loads(MANIFEST.read_text(encoding="utf-8"))
    assert re.fullmatch(r"[0-9a-f]{64}", man["kraken"]["sha256"])
    assert man["kraken"]["cache_name"] == man["kraken"]["doi"].replace("/", "_")
    assert man["kraken"]["bytes"] == 22874456 and man["kraken"]["license"] == "cc-by-4.0"
    t = man["trocr"]
    assert re.fullmatch(r"[0-9a-f]{40}", t["revision"]), "TrOCR must be pinned to a commit, not a branch"
    assert t["license_expected"] == "mit"
    assert "model.safetensors" in t["files"]
    for name, f in t["files"].items():
        assert isinstance(f["bytes"], int) and f["bytes"] > 0, name
        assert re.fullmatch(r"[0-9a-f]{64}", f["sha256"]), name


def test_check_file_fails_loudly_on_every_mismatch(tmp_path: Path, capsys) -> None:
    m = _mod()
    f = tmp_path / "w.bin"
    f.write_bytes(b"weights")
    good = hashlib.sha256(b"weights").hexdigest()
    rep = m.Report()
    assert not m.check_file(rep, "absent", tmp_path / "nope.bin", good, 7)
    assert not m.check_file(rep, "size", f, good, 8)
    assert not m.check_file(rep, "no pin", f, None, 7)
    assert not m.check_file(rep, "wrong sha", f, "0" * 64, 7)
    assert rep.fails == 4
    assert m.check_file(rep, "right", f, good, 7)
    assert rep.fails == 4
    assert rep.final() == 1
    out = capsys.readouterr().out
    assert sum(ln.startswith("FAIL ") for ln in out.splitlines()) == 4 and out.rstrip().endswith("NESTEGG-HTRLENS: FAIL 4")


def test_dry_run_writes_nothing_and_passes(tmp_path: Path, monkeypatch, capsys) -> None:
    before = sorted(p.name for p in NESTEGG.iterdir())
    monkeypatch.chdir(tmp_path)
    assert _mod().main(["--dry-run"]) == 0
    assert sorted(p.name for p in NESTEGG.iterdir()) == before
    assert list(tmp_path.iterdir()) == []
    assert capsys.readouterr().out.rstrip().endswith("NESTEGG-HTRLENS: PASS")


def test_measure_mode_can_never_pass() -> None:
    src = SCRIPT.read_text(encoding="utf-8")
    assert '"measure mode only prints hashes; it never verifies"' in src
    assert 'rep.row("FAIL", "TrOCR files"' in src


def test_no_secret_reads_or_settings_changes() -> None:
    src = SCRIPT.read_text(encoding="utf-8")
    for bad in ("ANTHROPIC_API_KEY", "RUNPOD_API_KEY", "keyring", "CredRead", "HF_TOKEN", "setx", "winreg",
                "os.environ[\"PATH\"]", "trust_remote_code"):
        assert bad not in src, bad
    # the offline switch is set only in the child process's own copy of the environment
    assert "dict(os.environ, HF_HUB_OFFLINE=\"1\"" in src
    assert "os.environ[\"HF_HUB_OFFLINE\"]" not in src


# --- Kraken model: independent of Zenodo being up, never a skip read as a pass -------------------------------

def _k(data: bytes = b"kraken-bytes") -> dict:
    return {"sha256": hashlib.sha256(data).hexdigest(), "file_name": "m.mlmodel", "doi": "10.0/x", "bytes": len(data)}


def _src(path: Path | None, calls: list, label: str):
    def get():
        calls.append(label)
        return path
    return get


def test_kraken_cache_hit_never_touches_zenodo(tmp_path: Path) -> None:
    m, k, calls = _mod(), _k(), []
    f = tmp_path / "c.bin"
    f.write_bytes(b"kraken-bytes")
    res = m.obtain_kraken(m.Report(), k, tmp_path, sources=(("CI cache", _src(f, calls, "cache")),
                                                              ("Zenodo", _src(None, calls, "zenodo"))))
    assert res == (f, "CI cache") and calls == ["cache"]


def test_kraken_zenodo_down_uses_saved_copy(tmp_path: Path, capsys) -> None:
    m, k, calls = _mod(), _k(), []
    f = tmp_path / "s.bin"
    f.write_bytes(b"kraken-bytes")
    rep = m.Report()
    res = m.obtain_kraken(rep, k, tmp_path, sources=(("CI cache", _src(None, calls, "cache")),
                                                       ("saved copies", _src(f, calls, "saved")),
                                                       ("Zenodo", _src(None, calls, "zenodo"))))
    assert res == (f, "saved copies") and calls == ["cache", "saved"] and rep.fails == 0


def test_kraken_wrong_bytes_are_refused_and_named(tmp_path: Path, capsys) -> None:
    m, k, calls = _mod(), _k(), []
    bad = tmp_path / "bad.bin"
    bad.write_bytes(b"other bytes")
    good = tmp_path / "good.bin"
    good.write_bytes(b"kraken-bytes")
    res = m.obtain_kraken(m.Report(), k, tmp_path, sources=(("CI cache", _src(bad, calls, "cache")),
                                                              ("Zenodo", _src(good, calls, "zenodo"))))
    assert res == (good, "Zenodo")
    assert "CI cache gave sha256" in capsys.readouterr().out


def test_kraken_no_source_is_a_loud_named_fail(tmp_path: Path, capsys) -> None:
    m, k = _mod(), _k()
    rep, calls = m.Report(), []
    res = m.obtain_kraken(rep, k, tmp_path, sources=(("CI cache", _src(None, calls, "a")),
                                                       ("saved copies", _src(None, calls, "b")),
                                                       ("Zenodo", _src(None, calls, "c"))))
    assert res is None and rep.fails == 1 and rep.final() == 1
    out = capsys.readouterr().out
    assert "CI cache: nothing" in out and "saved copies: nothing" in out and "Zenodo: nothing" in out
    assert k["sha256"] in out and out.rstrip().endswith("NESTEGG-HTRLENS: FAIL 1")


def test_kraken_success_fills_the_ci_cache_without_overwriting(tmp_path: Path, monkeypatch) -> None:
    m, k = _mod(), _k()
    cache = tmp_path / "cache"
    monkeypatch.setenv("NESTEGG_KRAKEN_CACHE_DIR", str(cache))
    f = tmp_path / "z.bin"
    f.write_bytes(b"kraken-bytes")
    assert m.obtain_kraken(m.Report(), k, tmp_path, sources=(("Zenodo", _src(f, [], "z")),))
    kept = cache / f"{k['sha256']}.mlmodel"
    assert kept.read_bytes() == b"kraken-bytes"
    kept.write_bytes(b"x")  # an existing cache file is never overwritten
    m.obtain_kraken(m.Report(), k, tmp_path, sources=(("Zenodo", _src(f, [], "z")),))
    assert kept.read_bytes() == b"x"


def test_kraken_flow_keeps_zenodo_as_last_fallback_and_retries() -> None:
    src = SCRIPT.read_text(encoding="utf-8")
    assert src.index('("CI cache"') < src.index('("saved copies"') < src.index('("Zenodo"')
    assert "ZENODO_TRIES = 3" in src and "no source gave the pinned bytes" in src


def test_workflow_wires_the_kraken_cache_into_both_steps() -> None:
    wf = (Path(__file__).resolve().parents[1] / ".github" / "workflows" / "nestegg-windows.yml").read_text(encoding="utf-8")
    sha = json.loads(MANIFEST.read_text(encoding="utf-8"))["kraken"]["sha256"]
    assert f"key: kraken-{sha}" in wf
    assert wf.count("NESTEGG_KRAKEN_CACHE_DIR: ${{ runner.temp }}/kraken-cache") == 2


# --- follow-up: pin the three places the second reviewer's mutants survived ----------------------------------

def test_kraken_ci_cache_file_is_named_by_the_pinned_sha256(tmp_path: Path, monkeypatch) -> None:
    m, k = _mod(), _k()
    monkeypatch.setenv("NESTEGG_KRAKEN_CACHE_DIR", str(tmp_path))
    assert m._from_cache_dir(k, tmp_path) is None
    (tmp_path / "wrong-name.mlmodel").write_bytes(b"kraken-bytes")
    assert m._from_cache_dir(k, tmp_path) is None  # only <sha256>.mlmodel counts
    named = tmp_path / (k["sha256"] + ".mlmodel")  # the literal convention, not rebuilt from the code
    named.write_bytes(b"kraken-bytes")
    assert m._from_cache_dir(k, tmp_path) == named
    monkeypatch.delenv("NESTEGG_KRAKEN_CACHE_DIR")
    assert m._from_cache_dir(k, tmp_path) is None


def test_kraken_fill_writes_the_name_the_lookup_reads(tmp_path: Path, monkeypatch) -> None:
    m, k = _mod(), _k()
    cache = tmp_path / "cache"
    monkeypatch.setenv("NESTEGG_KRAKEN_CACHE_DIR", str(cache))
    f = tmp_path / "z.bin"
    f.write_bytes(b"kraken-bytes")
    m.obtain_kraken(m.Report(), k, tmp_path, sources=(("Zenodo", _src(f, [], "z")),))
    assert (cache / (k["sha256"] + ".mlmodel")).is_file()
    assert m._from_cache_dir(k, tmp_path) == cache / (k["sha256"] + ".mlmodel")


def test_kraken_poisoned_cache_is_refused_and_not_reused(tmp_path: Path, monkeypatch, capsys) -> None:
    m, k = _mod(), _k()
    cache = tmp_path / "cache"
    cache.mkdir()
    poisoned = cache / (k["sha256"] + ".mlmodel")
    poisoned.write_bytes(b"POISONED")
    monkeypatch.setenv("NESTEGG_KRAKEN_CACHE_DIR", str(cache))
    good = tmp_path / "good.bin"
    good.write_bytes(b"kraken-bytes")
    res = m.obtain_kraken(m.Report(), k, tmp_path, sources=(("CI cache", lambda: m._from_cache_dir(k, tmp_path)),
                                                              ("Zenodo", _src(good, [], "z"))))
    assert res == (good, "Zenodo")  # the poisoned file was not the one returned
    assert "CI cache gave sha256" in capsys.readouterr().out
    assert poisoned.read_bytes() == b"POISONED"  # left as found; never overwritten, never deleted
    # and with nothing else to fall back on, the poisoned entry alone is a FAIL, not a pass
    rep = m.Report()
    assert m.obtain_kraken(rep, k, tmp_path, sources=(("CI cache", lambda: m._from_cache_dir(k, tmp_path)),
                                                       ("Zenodo", _src(None, [], "z")))) is None
    assert rep.fails == 1


def test_fetch_kraken_with_no_source_is_exactly_one_named_fail(tmp_path: Path, monkeypatch, capsys) -> None:
    m, man = _mod(), json.loads(MANIFEST.read_text(encoding="utf-8"))
    cache = tmp_path / "kcache"
    monkeypatch.setattr(m, "kraken_cache_dir", lambda: cache)
    monkeypatch.setattr(m, "_from_cache_dir", lambda k, w: None)
    monkeypatch.setattr(m, "_from_saved_copies", lambda r, k, w: None)
    monkeypatch.setattr(m, "_from_zenodo", lambda r, k, w: None)
    rep = m.Report()
    assert m.fetch_kraken(rep, man, False, False) is None
    out = capsys.readouterr().out
    assert rep.fails == 1  # one FAIL: no second "missing" row from carrying on after the failure
    assert "no source gave the pinned bytes" in out and "Zenodo: nothing" in out
    assert not (cache / man["kraken"]["cache_name"]).exists()


def test_fetch_kraken_measure_with_no_source_prints_no_measurement(tmp_path: Path, monkeypatch, capsys) -> None:
    m, man = _mod(), json.loads(MANIFEST.read_text(encoding="utf-8"))
    monkeypatch.setattr(m, "obtain_kraken", lambda rep, k, work, sources=None: (rep.row("FAIL", "Kraken model", "none"), None)[1])
    rep = m.Report()
    m.fetch_kraken(rep, man, False, True)
    out = capsys.readouterr().out
    assert rep.fails == 1 and "MEASURED" not in out


def test_fetch_kraken_copies_from_cache_and_leaves_the_source_in_place(tmp_path: Path, monkeypatch) -> None:
    m = _mod()
    data = b"kraken-bytes"
    man = {"kraken": {"doi": "10.0/x", "cache_name": "10.0_x", "sha256": hashlib.sha256(data).hexdigest(),
                      "bytes": len(data), "file_name": "m.mlmodel", "license": "cc-by-4.0"}}
    src = tmp_path / "ci-cache" / "src.mlmodel"
    src.parent.mkdir()
    src.write_bytes(data)
    cache = tmp_path / "kcache"
    monkeypatch.setattr(m, "kraken_cache_dir", lambda: cache)
    monkeypatch.setattr(m, "obtain_kraken", lambda rep, k, work, sources=None: (src, "CI cache"))
    rep = m.Report()
    m.fetch_kraken(rep, man, False, False)
    assert rep.fails == 0
    assert (cache / "10.0_x").read_bytes() == data
    assert src.read_bytes() == data  # copied, not moved: the cache / saved copy keeps its file
