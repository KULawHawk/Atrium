"""Guards for tools/nestegg/htrlens_models.py (Jake 11/21: every install includes the
HtrLens model files; a missing or changed file fails loudly, never silently)."""

from __future__ import annotations

import hashlib
import importlib.util
import io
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
    # (an allow-list copy since the child-environment audit of 12/22: the whole environment is no longer handed on)
    assert "ce.child_env(\"local\", {\"HF_HUB_OFFLINE\": \"1\"" in src
    assert "dict(os.environ" not in src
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


# --- Zenodo leg: a chunked answer has no Content-Length; the sha256 is still the only way to pass ------------------

class _Chunked(io.BytesIO):
    headers: dict = {}  # no Content-Length, as Zenodo's chunked downloads answer


def _opener(body: bytes | None, seen: list, record: bytes | None = None):
    def opener(request, timeout):
        url = request.full_url
        seen.append(url)
        if "/api/records/" in url and not url.endswith("/content"):
            if record is None:
                raise OSError("504 record")
            return _Chunked(record)
        if body is None:
            raise OSError("504 file")
        return _Chunked(body)
    return opener


def _zk(data: bytes = b"kraken-bytes") -> dict:
    return {**_k(data), "doi": "10.5281/zenodo.123", "url": "https://zenodo.org/records/123/files/m.mlmodel?download=1"}


_RECORD = json.dumps({"files": [
    {"key": "metadata.json", "links": {"self": "https://zenodo.org/api/records/123/files/metadata.json/content"}},
    {"key": "m.mlmodel", "links": {"self": "https://zenodo.org/api/records/123/files/m.mlmodel/content"}}]}).encode()


def _zsrc(m, rep, k, work, opener):
    return ("Zenodo", lambda: m._from_zenodo(rep, k, work, opener=opener))


def test_zenodo_chunked_answer_passes_on_the_right_sha(tmp_path: Path, capsys) -> None:
    m, k, seen = _mod(), _zk(), []
    rep = m.Report()
    got, label = m.obtain_kraken(rep, k, tmp_path, sources=(_zsrc(m, rep, k, tmp_path, _opener(b"kraken-bytes", seen, _RECORD)),))
    assert label == "Zenodo" and got.name == "m.mlmodel" and got.read_bytes() == b"kraken-bytes" and rep.fails == 0
    assert seen == ["https://zenodo.org/api/records/123", "https://zenodo.org/api/records/123/files/m.mlmodel/content"]


def test_zenodo_unreadable_record_uses_the_manifest_url(tmp_path: Path, capsys) -> None:
    m, k, seen = _mod(), _zk(), []
    rep = m.Report()
    assert m.obtain_kraken(rep, k, tmp_path, sources=(_zsrc(m, rep, k, tmp_path, _opener(b"kraken-bytes", seen)),))
    assert seen[-1] == k["url"] and "using the manifest url" in capsys.readouterr().out


def test_zenodo_wrong_bytes_warn_and_the_next_source_is_tried(tmp_path: Path, monkeypatch, capsys) -> None:
    m, k = _mod(), _zk()
    monkeypatch.setattr(m, "ZENODO_WAIT_SECONDS", (0, 0))
    good = tmp_path / "good.bin"
    good.write_bytes(b"kraken-bytes")
    for n, (body, said) in enumerate(((b"KRAKEN-BYTES", "Zenodo gave sha256"), (b"short", "got 5 bytes, pinned 12"))):
        work = tmp_path / str(n)
        work.mkdir()
        rep = m.Report()
        res = m.obtain_kraken(rep, k, work, sources=(_zsrc(m, rep, k, work, _opener(body, [], _RECORD)),
                                                       ("next", _src(good, [], "next"))))
        assert res == (good, "next") and rep.fails == 0
        assert said in capsys.readouterr().out


def test_zenodo_and_all_sources_down_is_a_fail(tmp_path: Path, monkeypatch, capsys) -> None:
    m, k, seen = _mod(), _zk(), []
    monkeypatch.setattr(m, "ZENODO_WAIT_SECONDS", (0, 0))
    rep = m.Report()
    res = m.obtain_kraken(rep, k, tmp_path, sources=(("CI cache", _src(None, [], "a")),
                                                       ("saved copies", _src(None, [], "b")),
                                                       _zsrc(m, rep, k, tmp_path, _opener(None, seen))))
    assert res is None and rep.fails == 1 and rep.final() == 1
    out = capsys.readouterr().out
    assert out.count("Zenodo try ") == 3 and "Zenodo: nothing" in out and out.rstrip().endswith("NESTEGG-HTRLENS: FAIL 1")


def test_saved_copies_leg_says_why_it_gave_nothing(tmp_path: Path, monkeypatch, capsys) -> None:
    m, k = _mod(), _zk()

    class Fake:
        def load_config(self):
            return {}

        def fetch_one(self, sha, size, name, dest, cfg, root, say):
            say(f"SKIP  {name:<28} saved models release: GitHub CLI not signed in")
            say(f"SAVED-COPY: FAIL {name}: not found")
            return 1

    monkeypatch.setattr(m, "_saved_copies_module", Fake)
    rep = m.Report()
    assert m._from_saved_copies(rep, k, tmp_path) is None and rep.fails == 0
    out = capsys.readouterr().out
    assert "WARN" in out and "saved models release: GitHub CLI not signed in" in out and "SAVED-COPY:" not in out


def test_saved_copies_token_reaches_only_the_fetch_step_never_a_fork_and_fails_by_name() -> None:
    """Decision 115 A (12/27/2026): SAVED_COPIES_READ_TOKEN lets the fetch step read the private saved copies.
    Only that step gets it, a fork pull request never does, and a missing or unusable token FAILs by name."""
    wf = (Path(__file__).resolve().parents[1] / ".github" / "workflows" / "nestegg-windows.yml").read_text(encoding="utf-8")
    assert wf.count("secrets.SAVED_COPIES_READ_TOKEN") == 1
    assert wf.count("GH_TOKEN:") == 1
    job = wf.split("  htrlens-models:", 1)[1].split("\n  phase2-parts:", 1)[0]
    fetch = job.split("- name: Fetch, verify and load offline", 1)[1].split("\n      - name:", 1)[0]
    assert "secrets.SAVED_COPIES_READ_TOKEN" in fetch
    assert "github.event.pull_request.head.repo.full_name == github.repository" in fetch.split("GH_TOKEN:", 1)[1].split("\n", 1)[0]
    assert "FAIL: the secret SAVED_COPIES_READ_TOKEN is missing or empty" in fetch
    assert "FAIL: SAVED_COPIES_READ_TOKEN cannot read KULawHawk/adastra-saved-copies" in fetch
    assert "gh api repos/KULawHawk/adastra-saved-copies --silent" in fetch
    assert "$env:GH_TOKEN\"" not in fetch and "Write-Host $env:GH_TOKEN" not in fetch  # never printed
    assert 'if ("$v" -ne \'NESTEGG-HTRLENS: PASS\')' in fetch  # pass rule unchanged
