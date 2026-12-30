"""Saved copies (Jake 11/23 12:40 AM CT, Decision 30 A): ordered locations, content-addressed, hash-checked every time."""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

NESTEGG = Path(__file__).resolve().parents[1] / "tools" / "nestegg"
sys.path.insert(0, str(NESTEGG))
import saved_copies as sc  # noqa: E402


def _cfg(*locs: dict) -> dict:
    return {"max_part_bytes": 10, "locations": list(locs)}


def test_shipped_config_is_ordered_home_release_origin_and_under_github_limit() -> None:
    cfg = sc.load_config()
    assert [loc["kind"] for loc in cfg["locations"]] == ["folder", "github_release", "github_release", "github_release", "origin"]
    assert [loc.get("tag") for loc in cfg["locations"] if loc["kind"] == "github_release"] == ["packages-v1", "models-v1", "programs-v1"]
    assert {loc["repo"] for loc in cfg["locations"] if loc["kind"] == "github_release"} == {"KULawHawk/adastra-saved-copies"}
    assert cfg["max_part_bytes"] < sc.GH_MAX_ASSET


def test_split_small_and_large_then_check_and_fetch(tmp_path: Path) -> None:
    small = tmp_path / "a.bin"
    small.write_bytes(b"12345")
    big = tmp_path / "big.bin"
    big.write_bytes(b"x" * 25)
    store = tmp_path / "store"
    e1 = sc.split(small, store, 10)
    e2 = sc.split(big, store, 10)
    assert (store / e1["sha256"]).is_file() and e1["parts"] == []
    assert [p["bytes"] for p in e2["parts"]] == [10, 10, 5]
    assert sc.check_folder(store, say=lambda *_: None) == 0
    cfg = _cfg({"name": "home", "kind": "folder", "path": str(store)})
    dest = tmp_path / "out" / "big.bin"
    assert sc.fetch(e2["sha256"], 25, "big.bin", dest, cfg, tmp_path, say=lambda *_: None) == "home"
    assert dest.read_bytes() == b"x" * 25


def test_changed_part_is_refused_and_next_location_used(tmp_path: Path) -> None:
    big = tmp_path / "big.bin"
    big.write_bytes(b"y" * 25)
    bad, good = tmp_path / "bad", tmp_path / "good"
    e = sc.split(big, bad, 10)
    sc.split(big, good, 10)
    (bad / f"{e['sha256']}.p002").write_bytes(b"z" * 10)  # tampered copy
    rows: list[str] = []
    cfg = _cfg({"name": "home", "kind": "folder", "path": str(bad)},
               {"name": "network drive", "kind": "folder", "path": str(good)})
    dest = tmp_path / "d.bin"
    assert sc.fetch(e["sha256"], 25, "big.bin", dest, cfg, tmp_path, say=rows.append) == "network drive"
    assert any("home" in r and "changed" in r for r in rows)
    assert sc.check_folder(bad, say=lambda *_: None) == 1
    assert not list(tmp_path.glob("*.joining*"))


def test_no_copy_matches_returns_none_and_writes_nothing(tmp_path: Path) -> None:
    rows: list[str] = []
    cfg = _cfg({"name": "home", "kind": "folder", "path": str(tmp_path / "missing")},
               {"name": "original site", "kind": "origin"})
    dest = tmp_path / "d.bin"
    assert sc.fetch("0" * 64, 5, "f", dest, cfg, tmp_path, say=rows.append) is None
    assert not dest.exists() and len(rows) == 2


def test_release_skipped_without_gh_sign_in(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(sc, "_gh_ok", lambda: False)
    rows: list[str] = []
    cfg = _cfg({"name": "GitHub release", "kind": "github_release", "repo": "o/r", "tag": "t"})
    assert sc.fetch("0" * 64, 5, "f", tmp_path / "d", cfg, tmp_path, say=rows.append) is None
    assert "not signed in" in rows[0] and "your own step" in rows[0]


def test_present_file_with_right_hash_is_not_fetched_again(tmp_path: Path) -> None:
    f = tmp_path / "f"
    f.write_bytes(b"abc")
    sha = hashlib.sha256(b"abc").hexdigest()
    assert sc.fetch(sha, 3, "f", f, _cfg(), tmp_path, say=lambda *_: None) == "already present"


def test_install_root_placeholder_expands(tmp_path: Path) -> None:
    assert sc.expand("{install_root}/saved", tmp_path) == tmp_path / "saved"
    json.dumps(sc.load_config())


def test_release_with_no_repo_is_skipped(tmp_path: Path) -> None:
    rel = {"name": "GitHub release", "kind": "github_release", "repo": "", "tag": "t"}
    rows: list[str] = []
    assert sc.fetch("0" * 64, 5, "f", tmp_path / "d", _cfg(rel), tmp_path, say=rows.append) is None
    assert "not chosen yet" in rows[0]


def _build():
    import importlib.util
    spec = importlib.util.spec_from_file_location("bsr", NESTEGG / "build_saved_release.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def test_failed_gh_call_says_why_and_masks_anything_secret(monkeypatch) -> None:
    """Run 45174686732 printed 35 bare 'exit status 1' rows; a FAIL row now carries gh's own words, never a token."""
    import subprocess
    m = _build()
    tok = "ghs_" + "A" * 36
    err = f"uploading x\nHTTP 502: Bad Gateway (https://uploads.github.com/x)\nAuthorization: token {tok}\n"
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a[0], 1, "", err))
    try:
        m.gh("release", "upload", "models-v1", "f")
        raise AssertionError("gh did not raise")
    except RuntimeError as exc:
        msg = str(exc)
    assert "HTTP 502: Bad Gateway" in msg and "exit 1" in msg and tok not in msg and "[masked]" in msg
    assert "github_pat_" not in m._gh_error("github_pat_" + "b" * 40) and len(m._gh_error("x" * 900)) <= 303
    assert m._gh_error("") == "no error text from gh"
    for line, secret in (("Authorization: Basic dXNlcjpwYXNzd29yZA==", "dXNlcjpwYXNzd29yZA=="),
                         ("proxy-authorization: Bearer abc.def.ghi", "abc.def.ghi"),
                         ("fatal: https://x-access-token:s3cr3tvalue@github.com/o/r", "s3cr3tvalue"),
                         ("token=sometokenvalue more words", "sometokenvalue"),
                         ("GH_TOKEN=ghvaluexyz gh: not logged in", "ghvaluexyz"),
                         ("env ACCESS_TOKEN=accessvalue123", "accessvalue123"),
                         ("config api_key=apikeyvalue456", "apikeyvalue456"),
                         ("X-Api-Key: headerkey789", "headerkey789"),
                         ("DB_PASSWD=pw000 failed", "pw000")):
        out = m._gh_error(line)
        assert secret not in out and "[masked]" in out, out
    assert "HTTP 422" in m._gh_error("HTTP 422: Validation Failed")  # ordinary errors pass through untouched
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a[0], 1, "", "nope"))
    assert m.gh("release", "view", "t", check=False).returncode == 1  # check=False still returns, as before


def test_measured_small_files_are_pinned_with_their_second_check() -> None:
    import json
    man = json.loads((NESTEGG / "models_pinned.json").read_text(encoding="utf-8"))
    pinned, stack = [], [man]
    while stack:
        node = stack.pop()
        if isinstance(node, dict):
            if "sha256_source" in node:
                pinned.append(node)
            assert node.get("unmeasured_reason", "").find("small non-LFS") < 0  # every small HF file now has a pin
            stack.extend(v for v in node.values() if isinstance(v, dict))
    assert all(len(p["sha256"]) == 64 for p in pinned)
    blob = [p for p in pinned if "git blob oid" in p["sha256_source"]]  # the small HF files, checked by git blob oid
    other = [p for p in pinned if p not in blob]  # files measured by download, each with an independent second check
    assert len(blob) == 130
    assert len(other) == 68  # pix2tex (2), RapidOCR (10 + 3 in its wheel), PP-Structure (4), surya (48), marker's font (1): each names its second check
    assert all("checked a second way" in p["sha256_source"] or "only second check" in p["sha256_source"] for p in other)


def test_release_build_lists_every_locked_package_and_pinned_model() -> None:
    m = _build()
    pk = m.package_items()
    assert len(pk) > 100 and all(len(i["sha256"]) == 64 for i in pk)
    # the Windows-only extras in parts.json (pywin32, pyreadline3, pywin32-ctypes) are in the release set with their own sha256
    by_name = {i["name"]: i["sha256"] for i in pk}
    for fn, h in (("pywin32-312-cp313-cp313-win_amd64.whl", "c53e878d15a1c44788082bfe712a905433473aa38f86375b7cf8b45e3acbaaf9"),
                  ("pyreadline3-3.5.6-py3-none-any.whl", "8449b734232e42a5dcd74048e39b60db2839a4c38cf3ae2bf7707d58b5389c0d"),
                  ("pywin32_ctypes-0.2.3-py3-none-any.whl", "8a1513379d709975552d202d942d9837758905c8d01eb82b8bcc30918929e7b8")):
        assert by_name.get(fn) == h
    assert not any(i["name"].startswith("colorama") and i["sha256"] == "" for i in pk)
    md = m.model_items()  # at least the HtrLens TrOCR files (hash-pinned) and Kraken
    assert any("trocr-base-handwritten" in i["name"] for i in md)
    assert all(i["url"].startswith("https://") for i in md)
    assert m._dist("torch-2.6.0+cu124-cp313-cp313-linux_x86_64.whl") == ("torch", "2.6.0+cu124")


def test_release_job_template_lives_outside_atrium_workflows() -> None:
    assert (NESTEGG / "release" / "build-saved-copy.yml").is_file()
    wf = (NESTEGG.parents[1] / ".github" / "workflows")
    assert not any("saved" in p.name for p in wf.iterdir())  # Atrium is public: never build the release here


def test_hf_snapshot_placed_from_saved_copy_only_when_every_file_matches(tmp_path: Path) -> None:
    store = tmp_path / "root" / "saved"
    files = {}
    for nm, data in (("config.json", b"{}"), ("model.safetensors", b"w" * 23)):
        f = tmp_path / nm
        f.write_bytes(data)
        e = sc.split(f, store, 10)
        files[nm] = {"bytes": len(data), "sha256": e["sha256"]}
    cfg = _cfg({"name": "home", "kind": "folder", "path": "{install_root}/saved"}, {"name": "o", "kind": "origin"})
    hub = tmp_path / "hub"
    snap = sc.place_hf_snapshot("org/m", "a" * 40, files, hub, cfg, tmp_path / "root", say=lambda *_: None)
    assert snap == hub / "models--org--m" / "snapshots" / ("a" * 40)
    assert (snap / "model.safetensors").read_bytes() == b"w" * 23
    assert (hub / "models--org--m" / "refs" / "main").read_text() == "a" * 40
    files["extra.bin"] = {"bytes": 1, "sha256": "f" * 64}  # not in any saved copy -> caller downloads instead
    assert sc.place_hf_snapshot("org/m", "b" * 40, files, hub, cfg, tmp_path / "root", say=lambda *_: None) is None
    files["extra.bin"] = {"bytes": 1, "sha256": None}  # unpinned file is never taken from a saved copy
    assert sc.place_hf_snapshot("org/m", "c" * 40, files, hub, cfg, tmp_path / "root", say=lambda *_: None) is None


def test_replaced_single_piece_file_is_refused(tmp_path: Path) -> None:
    """Reviewer 3 on #54: a whole (one-piece) file has no per-part hash, so only the joined-file check protects it.
    Removing that check must fail this test."""
    f = tmp_path / "model.bin"
    f.write_bytes(b"real weights")
    store = tmp_path / "store"
    e = sc.split(f, store, 1000)
    (store / e["sha256"]).write_bytes(b"fake weights")  # same size, different bytes
    rows: list[str] = []
    dest = tmp_path / "out.bin"
    cfg = _cfg({"name": "home", "kind": "folder", "path": str(store)})
    assert sc.fetch(e["sha256"], len(b"real weights"), "model.bin", dest, cfg, tmp_path, say=rows.append) is None
    assert not dest.exists() and "not the pinned" in rows[0]


def test_missing_copy_is_skip_but_changed_copy_is_warn(tmp_path: Path) -> None:
    """A copy that is simply absent is a SKIP row; one that is there with different bytes is a WARN row."""
    f = tmp_path / "a.bin"
    f.write_bytes(b"abc")
    e = sc.split(f, tmp_path / "home", 2_000_000_000)
    cfg = {"locations": [{"name": "home", "kind": "folder", "path": str(tmp_path / "home")}]}
    rows: list[str] = []
    (tmp_path / "home" / e["sha256"]).unlink()
    assert sc.fetch(e["sha256"], 3, "a.bin", tmp_path / "out" / "a.bin", cfg, tmp_path, say=rows.append) is None
    assert rows and rows[0].startswith("SKIP") and not any(r.startswith("WARN") for r in rows)
    (tmp_path / "home" / e["sha256"]).write_bytes(b"abd")
    rows.clear()
    assert sc.fetch(e["sha256"], 3, "a.bin", tmp_path / "out" / "a.bin", cfg, tmp_path, say=rows.append) is None
    assert rows and rows[0].startswith("WARN") and "a.bin" in rows[0] and "home" in rows[0]


def _source_pin():
    import importlib.util
    spec = importlib.util.spec_from_file_location("nestegg_source_pin", NESTEGG / "release" / "source_pin.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_source_pin_passes_only_when_tools_equal_the_pinned_atrium_commit(tmp_path: Path, capsys) -> None:
    """Reviewer 3 on #67: the saved-copies repository publishes only what a reviewed Atrium commit decided."""
    import shutil
    import subprocess
    sp = _source_pin()
    atr = tmp_path / "atrium"
    for src in sp.FILES:
        (atr / src).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(NESTEGG.parent.parent / src, atr / src)
    git = ["git", "-C", str(atr), "-c", "user.name=t", "-c", "user.email=t@t"]
    subprocess.run(["git", "init", "-q", str(atr)], check=True)
    subprocess.run(git + ["add", "-A"], check=True)
    subprocess.run(git + ["commit", "-qm", "pin"], check=True)
    sc_root = tmp_path / "saved-copies"
    for src, dst in sp.FILES.items():
        (sc_root / dst).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(atr / src, sc_root / dst)
    source = sc_root / "nestegg" / "SOURCE.txt"
    (atr / "tools" / "nestegg" / "release" / "build-saved-copy.yml").write_text("changed after the commit\n")
    assert sp.main(["make", "--commit", "HEAD", "--out", str(source), "--repo-dir", str(atr)]) == 0  # reads the commit, not the tree
    subprocess.run(git + ["checkout", "-q", "--", "."], check=True)
    verify = ["verify", "--source", str(source), "--root", str(sc_root), "--offline-from", str(atr)]
    assert sp.main(verify) == 0 and capsys.readouterr().out.strip().endswith(f"SOURCE-PIN: PASS {len(sp.FILES)}")

    (sc_root / "nestegg" / "saved_copies.json").write_text("{}")  # a tool changed on the saved-copies branch
    assert sp.main(verify) == 1 and "nestegg/saved_copies.json sha256" in capsys.readouterr().out
    shutil.copy(atr / "tools" / "nestegg" / "saved_copies.json", sc_root / "nestegg" / "saved_copies.json")

    (sc_root / "nestegg" / "extra.py").write_text("print(1)")  # an unpinned file the job could run
    assert sp.main(verify) == 1 and "nestegg/extra.py is in nestegg/ but not pinned" in capsys.readouterr().out
    (sc_root / "nestegg" / "extra.py").unlink()

    for extra in (".github/workflows/other.yml", ".github/actions/x/action.yml", ".github/dependabot.yml"):
        (sc_root / extra).parent.mkdir(parents=True, exist_ok=True)
        (sc_root / extra).write_text("on: push\n")  # reviewer 3's probe: a second workflow outside the pin
        assert sp.main(verify) == 1 and f"{extra} is in .github/ but not pinned" in capsys.readouterr().out
        (sc_root / extra).unlink()
    assert sp.main(verify) == 0
    capsys.readouterr()

    for planted in ("nestegg/__pycache__/saved_copies.cpython-313.pyc", "stray.pyc", "nestegg/__pycache__/x.opt-1.pyo"):
        (sc_root / planted).parent.mkdir(parents=True, exist_ok=True)
        (sc_root / planted).write_bytes(b"\x00planted")  # reviewer 3 on #68: Python would run this instead of the source
        assert sp.main(verify) == 1 and f"{planted} is compiled Python" in capsys.readouterr().out
        (sc_root / planted).unlink()
    (sc_root / "nestegg" / "__pycache__").rmdir()
    (sc_root / "tools_cache" / "__pycache__").mkdir(parents=True)  # even an empty cache folder is refused
    assert sp.main(verify) == 1 and "tools_cache/__pycache__ is compiled Python" in capsys.readouterr().out
    (sc_root / "tools_cache" / "__pycache__").rmdir()
    assert sp.main(verify) == 0
    capsys.readouterr()

    (atr / "tools" / "nestegg" / "saved_copies.py").write_text("# not what the commit holds\n")  # pin names other bytes
    assert sp.main(verify) == 1 and "tools/nestegg/saved_copies.py at Atrium" in capsys.readouterr().out


def test_release_job_refuses_to_publish_before_the_source_pin_passes() -> None:
    wf = (NESTEGG / "release" / "build-saved-copy.yml").read_text(encoding="utf-8")
    assert "compare/main...$c" in wf and "identical|behind)" in wf  # the pinned commit must be on Atrium main
    assert "raw.githubusercontent.com/KULawHawk/Atrium/$c/tools/nestegg/release/source_pin.py" in wf  # checker from the commit
    assert "branches: [main]" in wf and "claude/" not in wf  # Decision 48 A: publish only from main after a merge
    assert "if: github.ref == 'refs/heads/main'" in wf  # a manual run from another branch publishes nothing
    assert "needs: source-pin" in wf and "needs.source-pin.result == 'success'" in wf
    assert wf.count('python3 -I -B -X pycache_prefix="$RUNNER_TEMP/no-pyc" nestegg/build_saved_release.py') == 3
    assert "--kind packages --source nestegg/SOURCE.txt" in wf and "--kind models --source nestegg/SOURCE.txt" in wf
    assert "--kind programs --source nestegg/SOURCE.txt" in wf  # Decision 174 B
    jobs = wf.split("\njobs:\n", 1)[1]
    for job in ("packages", "models", "programs"):  # every publishing job waits on the source pin
        body = jobs.split(f"\n  {job}:\n", 1)[1].split("\n  ", 1)[0] if f"\n  {job}:\n" in jobs else ""
        assert "needs: source-pin" in body or "needs: [source-pin" in body, job


def test_release_build_lists_every_pinned_program_installer() -> None:
    """Decision 174 B: programs-v1 carries each Windows installer phase 1 uses, at its pinned sha256."""
    m = _build()
    items = {i["name"]: i for i in m.program_items()}
    assert set(items) == {"mupdf-1.23.0-windows.zip", "python-3.13.17-amd64.exe", "python-3.12.10-amd64.exe",
                          "Git-2.56.1-64-bit.exe", "gh_2.104.0_windows_amd64.msi", "Release-25.07.0-0.zip",
                          "VC_redist.x64.exe", "tesseract-ocr-w64-setup-5.4.0.20240606.exe",
                          "PowerShell-7.6.11-win-x64.zip", "uv-x86_64-pc-windows-msvc.zip",
                          "uv-x86_64-unknown-linux-gnu.tar.gz", "uv-aarch64-unknown-linux-gnu.tar.gz"}
    mu = items["mupdf-1.23.0-windows.zip"]
    assert mu["sha256"] == "702386666f0d5a7d968102759843509c2549c1a206489add6cd284f657393ff8"
    assert mu["url"] == "https://mupdf.com/downloads/archive/mupdf-1.23.0-windows.zip"
    assert items["Git-2.56.1-64-bit.exe"]["bytes"] == 66870448
    assert mu["bytes"] == 86192582  # measured by the programs-v1 publish run, now a pin
    assert all(i["bytes"] for i in items.values())  # every installer's size is pinned
    src = (NESTEGG / "release" / "source_pin.py").read_text(encoding="utf-8")
    assert '"tools/nestegg/programs_pinned.json": "nestegg/programs_pinned.json"' in src


def test_a_program_without_a_usable_pin_stops_the_build(tmp_path: Path, monkeypatch) -> None:
    import pytest
    m = _build()
    (tmp_path / "programs_pinned.json").write_text(json.dumps({"programs": {"x": {"sha256": "abc", "url": "https://e/x",
                                                                                 "file_name": "x"}}}), encoding="utf-8")
    monkeypatch.setattr(m, "HERE", tmp_path)
    with pytest.raises(SystemExit, match="no pinned sha256"):
        m.program_items()


def test_fetch_one_takes_a_saved_copy_only_and_never_overwrites(tmp_path: Path, monkeypatch, capsys) -> None:
    """Install-Prereqs.ps1 calls 'saved_copies.py fetch' for mutool (Decision 174 B): saved copies only, hash-checked."""
    import urllib.request
    monkeypatch.setattr(urllib.request, "urlretrieve", lambda *a, **k: (_ for _ in ()).throw(AssertionError("origin asked")))
    data = b"zip bytes"
    sha = hashlib.sha256(data).hexdigest()
    src = tmp_path / "z"
    src.write_bytes(data)
    sc.split(src, tmp_path / "root" / "saved", 5)
    cfg = _cfg({"name": "home copy", "kind": "folder", "path": "{install_root}/saved"},
               {"name": "original site", "kind": "origin"})
    dest = tmp_path / "kept" / "m.zip"
    assert sc.fetch_one(sha, len(data), "m.zip", dest, cfg, tmp_path / "root") == 0
    assert dest.read_bytes() == data and "SAVED-COPY: PASS m.zip from home copy" in capsys.readouterr().out
    other = tmp_path / "kept" / "o.zip"
    other.write_bytes(b"someone else's")
    assert sc.fetch_one(sha, len(data), "o.zip", other, cfg, tmp_path / "root") == 1
    assert other.read_bytes() == b"someone else's" and "left untouched" in capsys.readouterr().out
    assert sc.fetch_one("0" * 64, None, "none.zip", tmp_path / "none.zip", cfg, tmp_path / "root") == 1
    out = capsys.readouterr().out
    assert "SAVED-COPY: FAIL none.zip" in out and "not in this copy" in out and not (tmp_path / "none.zip").exists()
    assert sc.fetch_one("not-a-sha", None, "bad", tmp_path / "bad", cfg, tmp_path / "root") == 1


def test_installer_model_wheels_from_parts_json_are_saved() -> None:
    """en_core_web_sm is pinned only in parts.json; the models release must carry it (package-accounting check 11/23)."""
    m = _build()
    items = {i["sha256"]: i for i in m.model_items()}
    en = items["1932429db727d4bff3deed6b34cfc05df17794f4a52eeb26cf8928f7c1a0fb85"]
    assert en["name"] == "en_core_web_sm-3.8.0-py3-none-any.whl"
    assert en["bytes"] == 12806118
    assert en["url"].startswith("https://github.com/explosion/spacy-models/releases/download/")
    src = (NESTEGG / "release" / "source_pin.py").read_text(encoding="utf-8")
    assert '"tools/nestegg/parts.json": "nestegg/parts.json"' in src


def _pull_setup(tmp_path: Path, monkeypatch, exists: dict, indexes: dict):
    """Fake releases: exists[tag] says whether GitHub has the release; indexes[tag] says whether it has an INDEX.json."""
    monkeypatch.setattr(sc, "_gh_ok", lambda: True)
    monkeypatch.setattr(sc, "_release_exists", lambda repo, tag: exists[tag])
    data = b"pkg"
    sha = hashlib.sha256(data).hexdigest()
    src = tmp_path / "rel"
    src.mkdir()
    (src / sha).write_bytes(data)

    def fake_get(repo, tag, scratch):
        def get(nm):
            if nm == sc.INDEX:
                if not indexes.get(tag):
                    return None
                p = scratch / f"{tag}.{sc.INDEX}"
                p.write_text(json.dumps(entry), encoding="utf-8")
                return p
            p = scratch / nm
            p.write_bytes((src / nm).read_bytes())
            return p
        return get
    monkeypatch.setattr(sc, "_release_get", fake_get)
    entry = {sha: {"name": "pkg.whl", "bytes": len(data), "parts": []}}
    cfg = _cfg({"name": "packages-v1", "kind": "github_release", "repo": "o/r", "tag": "packages-v1"},
               {"name": "programs-v1", "kind": "github_release", "repo": "o/r", "tag": "programs-v1", "until_published": True})
    return cfg, entry, sha


def test_pull_skips_a_release_that_is_not_published_yet_and_pulls_the_rest(tmp_path: Path, monkeypatch, capsys) -> None:
    """Reviewer 3 on #114: programs-v1 is listed before its first publish; Pull must still bring every other release."""
    cfg, entry, sha = _pull_setup(tmp_path, monkeypatch, {"packages-v1": True, "programs-v1": False}, {"packages-v1": True})
    assert sc.pull(tmp_path / "home", cfg) == 0
    out = capsys.readouterr().out
    assert "SKIP  release o/r@programs-v1 is not published yet (marked until_published)" in out and out.strip().endswith("SAVED-COPIES: PASS")
    assert (tmp_path / "home" / sha).is_file()
    assert sha in json.loads((tmp_path / "home" / sc.INDEX).read_text(encoding="utf-8"))


def test_pull_still_fails_for_a_published_release_with_no_index(tmp_path: Path, monkeypatch, capsys) -> None:
    cfg, entry, sha = _pull_setup(tmp_path, monkeypatch, {"packages-v1": True, "programs-v1": True},
                                  {"packages-v1": False})
    assert sc.pull(tmp_path / "home", cfg) == 1
    assert "SAVED-COPIES: FAIL 1 (no INDEX.json in release o/r@packages-v1)" in capsys.readouterr().out


def test_pull_fails_when_an_unmarked_release_is_missing(tmp_path: Path, monkeypatch, capsys) -> None:
    """Reviewer 3 on #114: only a release marked until_published may be skipped; a missing packages-v1 is a FAIL."""
    cfg, entry, sha = _pull_setup(tmp_path, monkeypatch, {"packages-v1": False, "programs-v1": True}, {"programs-v1": True})
    assert sc.pull(tmp_path / "home", cfg) == 1
    out = capsys.readouterr().out
    assert "SAVED-COPIES: FAIL 1 (release o/r@packages-v1 does not exist)" in out and "PASS" not in out


def test_shipped_config_marks_no_release_until_published() -> None:
    """programs-v1 was published 11/26 8:31 PM CT (run 45928813430), so its until_published flag is gone: every listed
    release must now exist, and a missing one is a FAIL (reviewer 3 on #114)."""
    cfg = sc.load_config()
    assert [loc["tag"] for loc in cfg["locations"] if loc.get("until_published")] == []


# ---- SEC-8 (no delete of any kind; Decision 50 A covers only same-run scratch test folders) ------------------------

def _fake_release(tmp_path: Path, monkeypatch, data: bytes, max_part: int = 10):
    """One fake release holding `data`; counts every download so a test can see the home copy was used instead."""
    monkeypatch.setattr(sc, "_gh_ok", lambda: True)
    monkeypatch.setattr(sc, "_RELEASE_INDEX", {})
    src = tmp_path / "rel"
    f = tmp_path / "orig.bin"
    f.write_bytes(data)
    e = sc.split(f, src, max_part)
    calls: list[str] = []

    def fake_stream(repo, tag, nm, write):  # gh release download -O - : the piece's bytes, in chunks
        calls.append(nm)
        data = (src / nm).read_bytes()
        for i in range(0, len(data), 4):
            write(data[i:i + 4])
    monkeypatch.setattr(sc, "_gh_stream", fake_stream)
    monkeypatch.setattr(sc, "_release_index", lambda repo, tag: json.loads((src / sc.INDEX).read_text(encoding="utf-8")))
    cfg = _cfg({"name": "home copy", "kind": "folder", "path": "{install_root}/saved"},
               {"name": "models-v1", "kind": "github_release", "repo": "o/r", "tag": "models-v1"})
    return cfg, e, calls


def test_release_file_is_streamed_once_and_its_home_copy_is_a_read_only_link(tmp_path: Path, monkeypatch) -> None:
    """Option A (IN-11 disk, reviewer 3 conditions 1, 4, 5): the pieces stream straight into the placed file, each
    piece and the whole file hashed; only then is the home copy made, as a second name for the same bytes, stored
    whole (parts []) and read-only. The next install takes it from the home copy with no GitHub download."""
    import os
    import stat

    root = tmp_path / "root"
    cfg, e, calls = _fake_release(tmp_path, monkeypatch, b"m" * 25)
    dest = tmp_path / "out" / "w.bin"
    assert sc.fetch(e["sha256"], 25, "w.bin", dest, cfg, root, say=lambda *_: None) == "models-v1"
    assert calls == [f"{e['sha256']}.p00{i}" for i in (1, 2, 3)] and dest.read_bytes() == b"m" * 25
    home = root / "saved"
    assert sorted(p.name for p in home.iterdir()) == sorted([e["sha256"], sc.INDEX, sc.PLACED])  # no pieces, no temp files
    assert os.path.samefile(home / e["sha256"], dest) and dest.stat().st_nlink == 2
    assert not (dest.stat().st_mode & (stat.S_IWUSR | stat.S_IWGRP | stat.S_IWOTH))  # read-only covers both names
    assert json.loads((home / sc.INDEX).read_text(encoding="utf-8")) == {e["sha256"]: {"name": "orig.bin", "bytes": 25, "parts": []}}
    assert not list(dest.parent.glob("*.joining-*"))
    n = len(calls)
    dest2 = tmp_path / "out2" / "w.bin"
    assert sc.fetch(e["sha256"], 25, "w.bin", dest2, cfg, root, say=lambda *_: None) == "home copy"
    assert len(calls) == n and dest2.read_bytes() == b"m" * 25 and os.path.samefile(dest2, dest)
    assert sc.check_folder(home, say=lambda *_: None) == 0
    rows: list[str] = []
    assert sc.home_report(home, say=rows.append) == (1, 0, 0) and "linked" in rows[0]

def test_a_copy_missing_a_piece_writes_no_partial_file(tmp_path: Path) -> None:
    big = tmp_path / "big.bin"
    big.write_bytes(b"q" * 25)
    store = tmp_path / "store"
    e = sc.split(big, store, 10)
    (store / f"{e['sha256']}.p003").rename(tmp_path / "moved-away")
    rows: list[str] = []
    dest = tmp_path / "out" / "big.bin"
    assert sc.fetch(e["sha256"], 25, "big.bin", dest, _cfg({"name": "home", "kind": "folder", "path": str(store)}), tmp_path, say=rows.append) is None
    assert any("not in this copy" in r for r in rows)
    assert not dest.parent.exists() or not list(dest.parent.iterdir())


def test_a_wrong_join_leaves_its_file_and_says_where(tmp_path: Path) -> None:
    big = tmp_path / "big.bin"
    big.write_bytes(b"j" * 25)
    store = tmp_path / "store"
    e = sc.split(big, store, 10)  # every piece matches its own pin, but the INDEX names another whole-file sha256
    idx = {"1" * 64: {"name": "f", "bytes": 25, "parts": e["parts"]}}
    for i in (1, 2, 3):
        (store / f"{e['sha256']}.p00{i}").rename(store / f"{'1' * 64}.p00{i}")
    (store / sc.INDEX).write_text(json.dumps(idx), encoding="utf-8")
    rows: list[str] = []
    dest = tmp_path / "out" / "f.bin"
    assert sc.fetch("1" * 64, 25, "f", dest, _cfg({"name": "home", "kind": "folder", "path": str(store)}), tmp_path, say=rows.append) is None
    left = list(dest.parent.glob("f.bin.joining-*"))
    assert len(left) == 1 and left[0].read_bytes() == b"j" * 25 and not dest.exists()
    assert any(str(left[0]) in r and "nothing deleted" in r for r in rows)


def test_a_changed_whole_home_file_is_a_warn_and_is_neither_linked_nor_copied(tmp_path: Path) -> None:
    store = tmp_path / "store"
    store.mkdir()
    (store / ("1" * 64)).write_bytes(b"abc")  # stored whole under a sha256 it does not have
    (store / sc.INDEX).write_text(json.dumps({"1" * 64: {"name": "f", "bytes": 3, "parts": []}}), encoding="utf-8")
    rows: list[str] = []
    dest = tmp_path / "out" / "f.bin"
    assert sc.fetch("1" * 64, 3, "f", dest, _cfg({"name": "home", "kind": "folder", "path": str(store)}), tmp_path, say=rows.append) is None
    assert any(r.startswith("WARN") and "not the pinned" in r for r in rows), rows
    assert not dest.parent.exists() or not list(dest.parent.iterdir())
    assert sc.check_folder(store, say=rows.append) == 1
    assert sc.home_report(store, say=rows.append) == (0, 0, 1)

def test_a_different_file_at_dest_is_set_aside_never_replaced(tmp_path: Path) -> None:
    store = tmp_path / "store"
    f = tmp_path / "good.bin"
    f.write_bytes(b"good")
    e = sc.split(f, store, 10)
    dest = tmp_path / "out" / "good.bin"
    dest.parent.mkdir()
    dest.write_bytes(b"someone else's")
    assert sc.fetch(e["sha256"], 4, "good.bin", dest, _cfg({"name": "home", "kind": "folder", "path": str(store)}), tmp_path, say=lambda *_: None) == "home"
    assert dest.read_bytes() == b"good"
    kept = list(dest.parent.glob("good.bin.kept-*"))
    assert len(kept) == 1 and kept[0].read_bytes() == b"someone else's"


def test_a_wrong_download_from_the_original_site_is_left_and_named(tmp_path: Path, monkeypatch) -> None:
    import urllib.request

    monkeypatch.setattr(urllib.request, "urlretrieve", lambda url, to: Path(to).write_bytes(b"not it"))
    rows: list[str] = []
    dest = tmp_path / "out" / "x.whl"
    assert sc.fetch("2" * 64, None, "x.whl", dest, _cfg({"name": "original site", "kind": "origin"}), tmp_path,
                    origin_url="https://example.invalid/x.whl", say=rows.append) is None
    left = list(dest.parent.glob("x.whl.download-*"))
    assert len(left) == 1 and left[0].read_bytes() == b"not it" and not dest.exists()
    assert any("nothing deleted" in r for r in rows)


def _origin_with_free_space(tmp_path: Path, monkeypatch, free: int):
    """One original-site fetch of a 25-byte pinned file with `free` bytes free; records the order of check and download."""
    import shutil
    from collections import namedtuple

    data = b"w" * 25
    events: list[str] = []

    def usage(_path):
        events.append("free space read")
        return namedtuple("U", "total used free")(100, 100 - free, free)

    def download(url, to, say=None):
        events.append("download")
        Path(to).write_bytes(data)
    monkeypatch.setattr(shutil, "disk_usage", usage)
    monkeypatch.setattr(sc, "_download", download)
    rows: list[str] = []
    dest = tmp_path / "out" / "x.whl"
    got = sc.fetch(hashlib.sha256(data).hexdigest(), 25, "x.whl", dest, _cfg({"name": "original site", "kind": "origin"}),
                   tmp_path / "root", origin_url="https://example.invalid/x.whl", say=rows.append)
    return got, dest, rows, events


def test_original_site_download_is_refused_when_the_drive_lacks_room(tmp_path: Path, monkeypatch) -> None:
    got, dest, rows, events = _origin_with_free_space(tmp_path, monkeypatch, 24)
    assert got is None and "download" not in events, rows
    assert any(r.startswith("FAIL") and sc.NO_SPACE in r and "GB free" in r for r in rows), rows
    assert not dest.parent.exists() and not (tmp_path / "root").exists()  # nothing written


def test_original_site_download_proceeds_after_the_room_check(tmp_path: Path, monkeypatch) -> None:
    got, dest, rows, events = _origin_with_free_space(tmp_path, monkeypatch, 25)  # exactly the pinned size
    assert got == "original site" and dest.read_bytes() == b"w" * 25, rows
    assert events[:2] == ["free space read", "download"], events


def test_installer_code_run_on_the_pc_deletes_only_same_run_scratch_test_folders() -> None:
    """Every delete call left in the code an install runs on the PC is a scratch test folder made in the same run
    (Decision 50 A). Anything else is a FAIL here: set it aside or leave it, and say where (SEC-8)."""
    import re

    allowed = {
        ("install_parts.py", 'shutil.rmtree(envs / f"{name}-test", ignore_errors=True)  # used only for the proof; never left installed (Decision 50 A)'),
        ("install_parts.py", "shutil.rmtree(env, ignore_errors=True)"),  # _test_env: the folder it made a moment ago failed to install
    }
    bad = []
    pat = re.compile(r"rmtree\(|\.unlink\(|os\.remove\(|os\.rmdir\(|\.rmdir\(|TemporaryDirectory\(|Remove-Item|\brd /s|\bdel ")
    for name in ("Install-AdAstra.ps1", "Install-Prereqs.ps1", "fetch_code.py", "install_parts.py", "install_finish.py",
                 "saved_copies.py", "htrlens_models.py", "place_docling_models.py", "Install AdAstra.cmd"):
        for i, line in enumerate((NESTEGG / name).read_text(encoding="utf-8").splitlines(), 1):
            code = line.split("#")[0] if name.endswith(".py") else line
            if not pat.search(code):
                continue
            if (name, line.strip()) in allowed:
                continue
            if name == "saved_copies.py" and _in_func(NESTEGG / name, i, "check_folder"):
                continue  # `check` only: a read-only verify command, never run by the installer
            if name == "fetch_code.py" and _in_func(NESTEGG / name, i, "make_bundle"):
                continue  # make-bundle: run by the release builder, never by the installer
            if name == "htrlens_models.py" and "measure" in "".join((NESTEGG / name).read_text(encoding="utf-8").splitlines()[max(0, i - 4):i]):
                continue  # measure mode: run on CI to record the pins, never by the installer
            bad.append(f"{name}:{i}: {line.strip()}")
    assert not bad, bad


def _in_func(path: Path, lineno: int, func: str) -> bool:
    import ast

    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.FunctionDef) and node.name == func and node.lineno <= lineno <= (node.end_lineno or 0):
            return True
    return False


def test_a_failed_release_download_is_named_and_its_stale_piece_never_reused(tmp_path: Path, monkeypatch) -> None:
    """Reviewer 3 on #123: gh writes 100 bytes and exits 'no space left'. The row must carry gh's words, the partial
    must stay under its own name, and a stale file under the home copy's final name is set aside, never reused."""
    import os

    root = tmp_path / "root"
    data = b"s" * 25
    cfg, e, _ = _fake_release(tmp_path, monkeypatch, data, max_part=1000)
    good = sc._gh_stream

    def full_disk(repo, tag, nm, write):
        write(b"x" * 100)
        return "gh exit 1: write failed: no space left on device"
    monkeypatch.setattr(sc, "_gh_stream", full_disk)
    rows: list[str] = []
    dest = tmp_path / "out" / "w.bin"
    assert sc.fetch(e["sha256"], 25, "w.bin", dest, cfg, root, say=rows.append) is None
    assert any("no space left on device" in r and "nothing deleted" in r for r in rows), rows
    left = list(dest.parent.glob("w.bin.joining-*"))
    assert len(left) == 1 and left[0].read_bytes() == b"x" * 100 and not dest.exists()
    home = root / "saved"
    assert not (home / e["sha256"]).exists()
    # a stale file under the home copy's final name (an older installer's leftover) is set aside, not reused
    home.mkdir(parents=True)
    (home / e["sha256"]).write_bytes(b"x" * 100)
    monkeypatch.setattr(sc, "_gh_stream", good)
    assert sc.fetch(e["sha256"], 25, "w.bin", dest, cfg, root, say=lambda *_: None) == "models-v1"
    assert dest.read_bytes() == data and os.path.samefile(home / e["sha256"], dest)
    kept = list(home.glob(f"{e['sha256']}.kept-*"))
    assert len(kept) == 1 and kept[0].read_bytes() == b"x" * 100


def test_a_changed_streamed_piece_is_refused_and_left_named(tmp_path: Path, monkeypatch) -> None:
    root = tmp_path / "root"
    cfg, e, _ = _fake_release(tmp_path, monkeypatch, b"p" * 25)
    monkeypatch.setattr(sc, "_gh_stream", lambda repo, tag, nm, write: write(b"q" * 10))
    rows: list[str] = []
    dest = tmp_path / "out" / "w.bin"
    assert sc.fetch(e["sha256"], 25, "w.bin", dest, cfg, root, say=rows.append) is None
    assert any(r.startswith("WARN") and "p001" in r and "does not match" in r and "nothing deleted" in r for r in rows), rows
    assert not dest.exists() and len(list(dest.parent.glob("w.bin.joining-*"))) == 1
    assert not (root / "saved").exists()


def test_link_refused_makes_a_named_separate_copy_or_a_named_fail(tmp_path: Path, monkeypatch) -> None:
    """Reviewer 3 condition 2: another drive, FAT/exFAT or a share refuses the hard link. With room, a real copy
    is made and named; without room, a FAIL row names the file. A missing home copy never passes quietly."""
    import os
    import shutil
    from collections import namedtuple

    def no_link(a, b):
        raise OSError(17, "The system cannot move the file to a different disk drive")
    root = tmp_path / "root"
    cfg, e, _ = _fake_release(tmp_path, monkeypatch, b"c" * 25)
    monkeypatch.setattr(sc.os, "link", no_link)
    rows: list[str] = []
    dest = tmp_path / "out" / "w.bin"
    assert sc.fetch(e["sha256"], 25, "w.bin", dest, cfg, root, say=rows.append) == "models-v1"
    home = root / "saved"
    assert (home / e["sha256"]).read_bytes() == b"c" * 25 and not os.path.samefile(home / e["sha256"], dest)
    assert any(r.startswith("INFO") and "separate copy (hard link not possible" in r for r in rows), rows
    assert sc.home_report(home, say=lambda *_: None) == (0, 1, 0)
    # no room for the copy on the home drive: a FAIL row, and no INDEX entry claims a file that is not there
    root2 = tmp_path / "root2"
    real = shutil.disk_usage
    monkeypatch.setattr(shutil, "disk_usage", lambda p: real(p) if "root2" not in str(p) else namedtuple("U", "total used free")(100, 90, 10))
    rows = []
    dest2 = tmp_path / "out2" / "w.bin"
    assert sc.fetch(e["sha256"], 25, "w.bin", dest2, cfg, root2, say=rows.append) == "models-v1"
    assert dest2.read_bytes() == b"c" * 25
    assert any(r.startswith("FAIL") and "home copy: not made" in r and "hard link not possible" in r for r in rows), rows
    assert not (root2 / "saved" / sc.INDEX).exists()


def test_a_whole_home_file_over_2_gib_is_read_by_the_folder_reader_and_check(tmp_path: Path) -> None:
    """Reviewer 3 condition 5: a linked home file is one whole entry (parts []), larger than any release piece."""
    import os

    big = 2 * 1024**3 + 7
    home = tmp_path / "saved"
    home.mkdir()
    f = home / "tmp.bin"
    with f.open("wb") as fh:  # sparse: no real 2 GiB written
        fh.truncate(big)
    sha = sc.sha256_file(f)
    f.rename(home / sha)
    (home / sc.INDEX).write_text(json.dumps({sha: {"name": "big.safetensors", "bytes": big, "parts": []}}), encoding="utf-8")
    assert sc.check_folder(home, say=lambda *_: None) == 0
    dest = tmp_path / "out" / "big.safetensors"
    assert sc.fetch(sha, big, "big.safetensors", dest, _cfg({"name": "home", "kind": "folder", "path": str(home)}),
                    tmp_path, say=lambda *_: None) == "home"
    assert os.path.samefile(dest, home / sha) and dest.stat().st_size == big

def test_too_little_disk_for_the_file_is_a_fail_with_the_numbers(tmp_path: Path, monkeypatch) -> None:
    import shutil
    from collections import namedtuple

    root = tmp_path / "root"
    cfg, e, calls = _fake_release(tmp_path, monkeypatch, b"m" * 25)
    monkeypatch.setattr(shutil, "disk_usage", lambda p: namedtuple("U", "total used free")(100, 90, 10))
    rows: list[str] = []
    assert sc.fetch(e["sha256"], 25, "w.bin", tmp_path / "o" / "w.bin", cfg, root, say=rows.append) is None
    assert any(r.startswith("FAIL") and "needs about" in r and "GB free" in r for r in rows), rows
    assert not calls and not (root / "saved").exists()


def test_held_counts_linked_bytes_once(tmp_path: Path) -> None:
    import os

    (tmp_path / "a").write_bytes(b"x" * 1000)
    os.link(tmp_path / "a", tmp_path / "b")
    (tmp_path / "c").write_bytes(b"y" * 10)
    assert sc.held_bytes([tmp_path]) == 1010


def test_the_windows_proof_runs_its_logic_here_and_is_wired_into_the_windows_job(tmp_path: Path, capsys) -> None:
    """ci_windows_proof.py (coordinator 11/28 11:14 PM: the IN-11 run must not be the first test of new code) runs
    on the existing nestegg-windows saved-copy-pcc job, before its home copy is built, with no workflow change.
    Here it runs its logic; the Windows-only needs are SKIP rows. It refuses a folder that is not empty."""
    import importlib.util

    spec = importlib.util.spec_from_file_location("ci_windows_proof", NESTEGG / "ci_windows_proof.py")
    wp = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(wp)
    assert wp.main(["--work", str(tmp_path / "w")]) == 0
    out = capsys.readouterr().out
    assert out.strip().splitlines()[-1].startswith("NESTEGG-WINPROOF: PASS ")
    for n in (1, 2, 4, 5, 6, 7, 8, 9):
        assert f"PASS  {n} " in out
    assert wp.main(["--work", str(tmp_path / "w")]) == 1  # not empty: nothing overwritten
    helper = (NESTEGG / "ci_saved_copy_install.py").read_text(encoding="utf-8")
    assert "if windows_proof(root):\n        return 1" in helper.split("def home(", 1)[1]
    wf = (NESTEGG.parent.parent / ".github" / "workflows" / "nestegg-windows.yml").read_text(encoding="utf-8")
    assert "python -I $h home --root $root" in wf.split("  saved-copy-pcc:", 1)[1]


def test_a_full_disk_mid_stream_stops_gh_and_names_the_reason(tmp_path: Path, monkeypatch) -> None:
    """Reviewer 3 on #124: a write that fails mid-file (disk full) must not leave the installer waiting on gh's
    pipes. A fake gh writes 64 MB; the second chunk's write fails; gh is stopped and the reason is named."""
    import sys
    import threading

    fake = tmp_path / "gh"
    fake.write_text(f"#!{sys.executable}\nimport sys\nfor _ in range(64):\n    sys.stdout.buffer.write(b'x' * (1 << 20))\n"
                    "sys.stderr.write('e' * 200000)\n", encoding="utf-8")
    fake.chmod(0o755)
    monkeypatch.setattr(sc.shutil, "which", lambda name: str(fake))
    n = [0]

    def write(b: bytes) -> None:
        n[0] += 1
        if n[0] == 2:
            raise OSError(28, "No space left on device")
    out: list = []
    t = threading.Thread(target=lambda: out.append(sc._gh_stream("o/r", "t", "x", write)), daemon=True)
    t.start()
    t.join(60)
    assert not t.is_alive(), "_gh_stream is still waiting on gh"
    assert out == ["could not write the file (No space left on device)"]
    # gh's own error text larger than a pipe buffer is still read without blocking a successful stream
    out.clear()
    t = threading.Thread(target=lambda: out.append(sc._gh_stream("o/r", "t", "x", lambda b: None)), daemon=True)
    t.start()
    t.join(60)
    assert not t.is_alive() and out == [None]


def test_a_rerun_gives_an_already_present_file_its_home_copy_or_a_named_fail(tmp_path: Path, monkeypatch) -> None:
    """Reviewer 3 on #124: after "home copy: not made", a re-run found the placed file "already present" and said
    nothing. Now the already-present path makes the home copy too, and the Doctor's PLACED check names any gap."""
    import os
    import shutil
    from collections import namedtuple

    root = tmp_path / "root"
    cfg, e, _ = _fake_release(tmp_path, monkeypatch, b"r" * 25)

    def refuse(a, b):
        raise OSError(17, "not the same device")
    real_usage = shutil.disk_usage
    monkeypatch.setattr(sc.os, "link", refuse)
    monkeypatch.setattr(shutil, "disk_usage", lambda p: real_usage(p) if "saved" not in str(p) else namedtuple("U", "total used free")(100, 90, 10))
    rows: list[str] = []
    dest = tmp_path / "out" / "w.bin"
    assert sc.fetch(e["sha256"], 25, "w.bin", dest, cfg, root, say=rows.append) == "models-v1"
    assert any("home copy: not made" in r for r in rows)
    home = root / "saved"
    gaps: list[str] = []
    assert sc.placed_report(home, say=gaps.append) == 1 and str(dest) in gaps[0]
    # re-run, still no room: the already-present file gets a named FAIL again, never silence
    rows.clear()
    assert sc.fetch(e["sha256"], 25, "w.bin", dest, cfg, root, say=rows.append) == "already present"
    assert any(r.startswith("FAIL") and "home copy: not made" in r for r in rows), rows
    # re-run with the link allowed: the already-present file is linked into the home copy and the gap closes
    monkeypatch.undo()
    (tmp_path / "again").mkdir()
    cfg, e, _ = _fake_release(tmp_path / "again", monkeypatch, b"r" * 25)
    assert sc.fetch(e["sha256"], 25, "w.bin", dest, cfg, root, say=lambda *_: None) == "already present"
    assert os.path.samefile(home / e["sha256"], dest)
    assert sc.placed_report(home, say=lambda *_: None) == 0
    assert sc.home_report(home, say=lambda *_: None) == (1, 0, 0)


def test_source_pin_lists_every_hash_list() -> None:
    """A hash list added to locks/ but not to FILES was refused by the build job (packages-v1, 12/8): the saved copy
    builder reads every locks/SHA256SUMS_*.txt, so the pin must list every one of them."""
    sp = _source_pin()
    on_disk = {f"tools/nestegg/locks/{f.name}" for f in (NESTEGG / "locks").glob("SHA256SUMS_*.txt")}
    pinned = {s for s in sp.FILES if s.startswith("tools/nestegg/locks/SHA256SUMS_")}
    assert on_disk and on_disk == pinned, sorted(on_disk ^ pinned)


def test_download_helper_is_defined_before_the_script_entry_point() -> None:
    """Run as a script, saved_copies.py calls main() at import time; _download must already exist by then."""
    src = (Path(__file__).resolve().parents[1] / "tools" / "nestegg" / "saved_copies.py").read_text(encoding="utf-8")
    assert src.index("def _download(") < src.index('if __name__ == "__main__":')


def test_the_kraken_model_is_in_the_models_release() -> None:
    """The kraken entry had a doi but no url, so the build skipped it and no saved copy existed (12/22). It is saved now."""
    m = _build()
    k = {i["sha256"]: i for i in m.model_items()}["1ed39e732b26ccdd0f14b9abd3edc66c4b04a02e3d827d7f9e96a7fe7b585b64"]
    assert k["name"] == "catmus-print-fondue-large.mlmodel" and k["bytes"] == 22874456
    assert k["url"].startswith("https://zenodo.org/records/10592716/files/")


def test_a_model_entry_with_no_url_fails_the_build_unless_it_says_why(tmp_path, monkeypatch) -> None:
    """12/22: the Kraken entry had a doi and no url and the build skipped it without a word."""
    import json
    import shutil
    m = _build()
    here = tmp_path / "nest"
    here.mkdir()
    for f in ("htrlens_models.json", "models_pinned.json", "parts.json"):
        shutil.copy(NESTEGG / f, here / f)
    monkeypatch.setattr(m, "HERE", here)
    m.model_items()  # the shipped files pass
    p = here / "htrlens_models.json"
    d = json.loads(p.read_text(encoding="utf-8"))
    url = d["kraken"].pop("url")
    p.write_text(json.dumps(d), encoding="utf-8")
    try:
        m.model_items()
        raise AssertionError("an entry with no url must fail the build")
    except SystemExit as e:
        assert "catmus-print-fondue-large.mlmodel" in str(e) and "no url" in str(e)
    for bad in ("", "   ", "x", "short reason", True, ["a long enough sentence in a list"], 5):  # not a real reason
        d["kraken"]["no_saved_copy_reason"] = bad
        p.write_text(json.dumps(d), encoding="utf-8")
        try:
            m.model_items()
            raise AssertionError(f"reason {bad!r} must be refused")
        except SystemExit as e:
            assert "no url" in str(e)
    d["kraken"]["no_saved_copy_reason"] = "held back until the licence of this copy is confirmed"
    p.write_text(json.dumps(d), encoding="utf-8")
    assert m.model_items()  # an explicit, real reason is accepted
    d["kraken"].pop("no_saved_copy_reason")
    d["kraken"]["url"] = url
    p.write_text(json.dumps(d), encoding="utf-8")
    assert any(i["name"] == "catmus-print-fondue-large.mlmodel" for i in m.model_items())


def test_a_sha_only_entry_with_no_saved_parent_fails_but_a_covered_one_does_not(tmp_path, monkeypatch) -> None:
    """Older behaviour skipped any entry with a sha256 and neither url nor doi. Covered: files inside a saved archive (url
    parent), a Hub repo's files, a package-bundled group. Anything else must fail the build."""
    import json
    import shutil
    m = _build()
    here = tmp_path / "nest"
    here.mkdir()
    for f in ("htrlens_models.json", "models_pinned.json", "parts.json"):
        shutil.copy(NESTEGG / f, here / f)
    monkeypatch.setattr(m, "HERE", here)
    p = here / "models_pinned.json"
    d = json.loads(p.read_text(encoding="utf-8"))
    d["readers"]["Orphan"] = {"models": {"m": {"file_name": "orphan.bin", "sha256": "ab" * 32, "bytes": 5}}}
    p.write_text(json.dumps(d), encoding="utf-8")
    try:
        m.model_items()
        raise AssertionError("an orphan sha-only entry must fail the build")
    except SystemExit as e:
        assert "orphan.bin" in str(e) and "no saved parent" in str(e)
    d["readers"]["Orphan"]["models"]["m"]["url"] = "https://example.invalid/orphan.bin"  # given a url it is saved
    p.write_text(json.dumps(d), encoding="utf-8")
    assert any(i["name"] == "orphan.bin" for i in m.model_items())


def test_reason_boundary_and_strip_are_pinned() -> None:
    m = _build()
    assert not m._valid_reason(" " * 20) and not m._valid_reason("a" * 19) and not m._valid_reason("  " + "a" * 17 + "  ")
    assert m._valid_reason("a" * 20) and m._valid_reason("  " + "a" * 20 + "  ")


def _tar_and_wheel(tmp_path):
    import hashlib
    import io
    import tarfile
    import zipfile
    files = {"a.bin": b"alpha", "b.bin": b"beta"}
    tp = tmp_path / "p.tar"
    with tarfile.open(tp, "w") as tf:
        for n, b in files.items():
            ti = tarfile.TarInfo(n)
            ti.size = len(b)
            tf.addfile(ti, io.BytesIO(b))
    wp = tmp_path / "w.whl"
    with zipfile.ZipFile(wp, "w") as zf:
        for n, b in files.items():
            zf.writestr("pkg/models/" + n, b)
    sha = lambda p: hashlib.sha256(p.read_bytes()).hexdigest()
    hs = {n: hashlib.sha256(b).hexdigest() for n, b in files.items()}
    return tp, wp, sha(tp), sha(wp), hs


def test_prove_contained_checks_every_child_is_really_inside_its_parent(tmp_path) -> None:
    import shutil
    m = _build()
    tp, wp, tsha, wsha, hs = _tar_and_wheel(tmp_path)
    fetch = lambda url, dest: shutil.copy(tp if url.endswith(".tar") else wp, dest)
    def item(kind, kids, psha):
        url = "https://example.invalid/p.tar" if kind == "archive" else "https://example.invalid/w.whl"
        return {"kind": kind, "in": "x.json", "parent": {"name": url.rsplit("/", 1)[-1], "sha256": psha, "bytes": None, "url": url}, "children": kids}
    ok = [item("archive", dict(hs), tsha), item("wheel", dict(hs), wsha)]
    assert m.prove_contained(ok, fetch) == []
    bad_child = [item("archive", {**hs, "c.bin": "0" * 64}, tsha)]  # a child that is NOT inside
    assert any("c.bin" in p and "is not inside" in p for p in m.prove_contained(bad_child, fetch))
    bad_wheel = [item("wheel", {"c.bin": "1" * 64}, wsha)]
    assert any("c.bin" in p for p in m.prove_contained(bad_wheel, fetch))
    wrong_parent = [item("archive", dict(hs), "2" * 64)]  # the site sent other bytes than the pin
    assert any("not the pin" in p for p in m.prove_contained(wrong_parent, fetch))
    def boom(url, dest):
        raise OSError("down")
    assert any("could not be read" in p for p in m.prove_contained(ok, boom))  # unreadable = nothing proven, loudly


def test_shipped_contained_entries_are_all_listed_with_a_parent() -> None:
    items = _build().contained_items()
    names = {i["parent"]["name"] for i in items}
    assert "rapidocr-3.10.0-py3-none-any.whl" in names and len(items) == 5
    assert sum(len(i["children"]) for i in items) == 15  # 12 kept_files + 3 rapidocr onnx


def test_a_file_under_a_hub_repo_entry_that_add_hf_did_not_save_fails(tmp_path, monkeypatch) -> None:
    """Hub repo files are saved one by one from the pinned revision (add_hf); anything else with a sha256 nested under such an
    entry is not saved by that line and must not pass unproven."""
    import json
    import shutil
    m = _build()
    here = tmp_path / "nest"
    here.mkdir()
    for f in ("htrlens_models.json", "models_pinned.json", "parts.json"):
        shutil.copy(NESTEGG / f, here / f)
    monkeypatch.setattr(m, "HERE", here)
    p = here / "htrlens_models.json"
    d = json.loads(p.read_text(encoding="utf-8"))
    d["trocr"]["extra_note"] = {"file_name": "stray.bin", "sha256": "cd" * 32}
    p.write_text(json.dumps(d), encoding="utf-8")
    try:
        m.model_items()
        raise AssertionError("a sha256 nested under a Hub repo entry but never saved must fail")
    except SystemExit as e:
        assert "stray.bin" in str(e)


def test_main_runs_the_contained_proof_and_a_problem_fails_the_models_build(monkeypatch, capsys) -> None:
    import subprocess
    m = _build()
    seen = []
    monkeypatch.setattr(m, "prove_contained", lambda items, fetch=None: seen.append(len(items)) or ["x.json: a.bin is not inside p.tar"])
    monkeypatch.setattr(m, "release_assets", lambda repo, tag: set())
    monkeypatch.setattr(m, "gh", lambda *a, **k: subprocess.CompletedProcess(a, 0, "", ""))
    monkeypatch.setattr(m, "model_items", lambda: [{"sha256": "ab" * 32, "name": "one.bin", "bytes": 1, "url": "https://example.invalid/one.bin"}])
    monkeypatch.setattr(m.urllib.request, "urlretrieve", lambda url, dest: (_ for _ in ()).throw(OSError("no network in test")))
    rc = m.main(["--repo", "o/r", "--kind", "models"])
    out = capsys.readouterr().out
    assert seen == [5] and rc == 1  # the proof ran over the five shipped parents
    assert "FAIL  contained file  x.json: a.bin is not inside p.tar" in out
    seen.clear()
    m.main(["--repo", "o/r", "--kind", "packages", "--dry-run"])
    assert seen == []  # only the models build proves contents


def test_a_parent_with_no_download_address_is_a_problem_not_a_pass(monkeypatch) -> None:
    m = _build()
    monkeypatch.setattr(m, "package_url", lambda fn: None)
    item = {"kind": "wheel", "in": "x.json", "parent": {"name": "zzz-1.0-py3-none-any.whl", "sha256": "ef" * 32, "bytes": None, "url": None},
            "children": {"a.bin": "ab" * 32}}
    probs = m.prove_contained([item], lambda url, dest: (_ for _ in ()).throw(AssertionError("must not fetch")))
    assert len(probs) == 1 and "no download address" in probs[0] and "zzz-1.0" in probs[0]


def test_a_proof_problem_alone_fails_the_models_build_even_when_every_download_succeeds(monkeypatch, capsys) -> None:
    """The earlier main() test also failed the download, so rc was 1 anyway. Here the file downloads and verifies, saves
    (PASS row), and ONLY the containment proof fails: rc must still be 1."""
    import hashlib
    import subprocess
    m = _build()
    data = b"payload"
    sha = hashlib.sha256(data).hexdigest()
    monkeypatch.setattr(m, "prove_contained", lambda items, fetch=None: ["x.json: a.bin is not inside p.tar"])
    monkeypatch.setattr(m, "release_assets", lambda repo, tag: set())
    monkeypatch.setattr(m, "gh", lambda *a, **k: subprocess.CompletedProcess(a, 0, "", ""))
    monkeypatch.setattr(m, "model_items", lambda: [{"sha256": sha, "name": "one.bin", "bytes": len(data), "url": "https://example.invalid/one.bin"}])
    monkeypatch.setattr(m.urllib.request, "urlretrieve", lambda url, dest: Path(dest).write_bytes(data))
    rc = m.main(["--repo", "o/r", "--kind", "models"])
    out = capsys.readouterr().out
    assert "FAIL  contained file  x.json: a.bin is not inside p.tar" in out
    assert "PASS  one.bin" not in out  # a proof FAIL stops the run before any download or upload
    assert rc == 1 and "SAVED-RELEASE: FAIL 1" in out and "nothing was uploaded" in out
    monkeypatch.setattr(m, "prove_contained", lambda items, fetch=None: [])
    assert m.main(["--repo", "o/r", "--kind", "models"]) == 0  # and with nothing wrong the same run passes


def test_a_directory_member_in_an_archive_does_not_break_the_proof(tmp_path) -> None:
    import hashlib
    import io
    import shutil
    import tarfile
    m = _build()
    tp = tmp_path / "d.tar"
    body = b"inside"
    with tarfile.open(tp, "w") as tf:
        d = tarfile.TarInfo("sub")
        d.type = tarfile.DIRTYPE
        tf.addfile(d)
        ti = tarfile.TarInfo("sub/a.bin")
        ti.size = len(body)
        tf.addfile(ti, io.BytesIO(body))
    psha = hashlib.sha256(tp.read_bytes()).hexdigest()
    item = {"kind": "archive", "in": "x.json", "parent": {"name": "d.tar", "sha256": psha, "bytes": None, "url": "https://example.invalid/d.tar"},
            "children": {"a.bin": hashlib.sha256(body).hexdigest()}}
    fetch = lambda url, dest: shutil.copy(tp, dest)
    assert m.prove_contained([item], fetch) == []
    item["children"] = {"sub": hashlib.sha256(b"").hexdigest()}  # a directory is not a file: the empty-file hash is not "inside"
    assert any("is not inside" in p for p in m.prove_contained([item], fetch))


def test_a_proof_fail_uploads_nothing_not_even_source_or_index(monkeypatch, tmp_path) -> None:
    """Reviewers C1: on a proof FAIL the build used to go on and upload the other files. Now no gh upload, no download,
    no INDEX/SOURCE/measured_pins upload happens at all, for models and for programs."""
    import subprocess
    for kind, fn in (("models", "model_items"), ("programs", "program_items")):
        m = _build()
        calls = []
        monkeypatch.setattr(m, "prove_contained", lambda items, fetch=None: ["x.json: a.bin is not inside p.tar"])
        monkeypatch.setattr(m, "release_assets", lambda repo, tag: calls.append("assets") or {"INDEX.json"})
        monkeypatch.setattr(m, "gh", lambda *a, **k: calls.append(a) or subprocess.CompletedProcess(a, 0, "", ""))
        monkeypatch.setattr(m, fn, lambda: [{"sha256": None, "name": "one.bin", "bytes": 1, "url": "https://example.invalid/one.bin"}])
        monkeypatch.setattr(m.urllib.request, "urlretrieve", lambda url, dest: calls.append("download"))
        src = tmp_path / "SOURCE.txt"
        src.write_text("x", encoding="utf-8")
        assert m.main(["--repo", "o/r", "--kind", kind, "--source", str(src)]) == 1
        assert calls == [], (kind, calls)  # not one upload, download or release lookup
