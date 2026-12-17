"""Guards for tools/nestegg/fetch_code.py (go-live item 21: the five repos at one release).

Local bare repos stand in for GitHub (fetch_code.GITHUB is the one URL base), so the real git
clone / fetch / checkout / bundle path runs here with no network and no sign-in.
"""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

NESTEGG = Path(__file__).resolve().parents[1] / "tools" / "nestegg"


def _mod():
    spec = importlib.util.spec_from_file_location("nestegg_fetch_code_t", NESTEGG / "fetch_code.py")
    m = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = m
    spec.loader.exec_module(m)
    return m


def _git(*args: str, cwd: Path | None = None) -> str:
    r = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True)
    return r.stdout.strip()


@pytest.fixture()
def world(tmp_path: Path, monkeypatch):
    """Five tiny repos published as bare repos under a fake GitHub, plus a pins file naming them."""
    for k, v in {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid", "GIT_COMMITTER_NAME": "t",
                 "GIT_COMMITTER_EMAIL": "t@example.invalid", "GIT_CONFIG_NOSYSTEM": "1",
                 "HOME": str(tmp_path / "home")}.items():
        monkeypatch.setenv(k, v)
    (tmp_path / "home").mkdir()
    m = _mod()
    hub = tmp_path / "hub"
    repos = {}
    for name in m.REPO_DIRS:
        work = tmp_path / "work" / name
        work.mkdir(parents=True)
        _git("init", "-q", "-b", "main", cwd=work)
        (work / "README.md").write_text(f"{name} one\n", encoding="utf-8")
        _git("add", ".", cwd=work)
        _git("commit", "-q", "-m", "one", cwd=work)
        first = _git("rev-parse", "HEAD", cwd=work)
        (work / "README.md").write_text(f"{name} two\n", encoding="utf-8")
        _git("commit", "-q", "-am", "two", cwd=work)
        bare = hub / "Owner" / f"{name}.git"
        bare.parent.mkdir(parents=True, exist_ok=True)
        _git("clone", "-q", "--bare", str(work), str(bare))
        repos[name] = {"repo": f"Owner/{name}", "commit": first}  # pinned to the OLDER commit on purpose
    pins = tmp_path / "pins.json"
    pins.write_text(json.dumps({"schema": 1, "release": "RC-test", "status": "draft", "repos": repos}), encoding="utf-8")
    monkeypatch.setattr(m, "GITHUB", hub.as_uri())
    monkeypatch.setattr(shutil, "which", lambda name, *a, **k: "/fake/gh" if name == "gh" else None)
    return m, pins, repos, tmp_path


def test_shipped_pins_are_valid_and_a_draft() -> None:
    m = _mod()
    assert m.PINS == NESTEGG / "release_pins.json"   # the shipped file beside the module, not a hand-made copy
    pins, probs = m.load_pins(m.PINS)
    assert probs == [] and pins is not None
    assert set(pins["repos"]) == set(m.REPO_DIRS)
    # only Jake's RC manifest may mark a release tested; the installer always says HOLD until then
    assert pins["status"] == "draft"


@pytest.mark.parametrize("change,needle", [
    (lambda d: d.update(schema=2), "schema must be 1"),
    (lambda d: d.update(status="ok"), "status must be one of"),
    (lambda d: d.update(release=""), "release must name"),
    (lambda d: d["repos"].pop("sequoia"), "missing sequoia"),
    (lambda d: d["repos"].update(extra={"repo": "a/b", "commit": "0" * 40}), "unknown extra"),
    (lambda d: d["repos"]["atrium"].update(commit="50b0ecd"), "full 40-character"),
    (lambda d: d["repos"]["atrium"].update(commit="A" * 40), "full 40-character"),
    (lambda d: d["repos"]["atrium"].update(repo="no-slash"), "OWNER/NAME"),
])
def test_bad_pins_are_refused_with_the_reason(tmp_path: Path, change, needle) -> None:
    m = _mod()
    doc = json.loads(m.PINS.read_text(encoding="utf-8"))
    change(doc)
    p = tmp_path / "p.json"
    p.write_text(json.dumps(doc), encoding="utf-8")
    pins, probs = m.load_pins(p)
    assert pins is None and any(needle in x for x in probs), probs


def test_fetch_from_github_checks_out_each_pin_byte_exact(world, capsys) -> None:
    m, pins_file, repos, tmp = world
    src = tmp / "AdAstra" / "src"
    rc = m.main(["fetch", "--src", str(src), "--pins", str(pins_file)])
    out = capsys.readouterr().out
    assert rc == 2 and out.rstrip().splitlines()[-1].startswith("NESTEGG-CODE: HOLD 1, PASS 5"), out
    for name, pin in repos.items():
        d = src / name
        assert _git("rev-parse", "HEAD", cwd=d) == pin["commit"]
        assert (d / "README.md").read_text(encoding="utf-8") == f"{name} one\n"
        assert _git("config", "--local", "core.autocrlf", cwd=d) == "false"
        assert _git("config", "--local", "core.eol", cwd=d) == "lf"
        assert _git("status", "--porcelain", cwd=d) == ""
    assert "is a draft, not a tested release" in out
    # a second run leaves a copy that is already right alone
    rc = m.main(["fetch", "--src", str(src), "--pins", str(pins_file)])
    out = capsys.readouterr().out
    assert rc == 2 and out.count("left as it is") == 5
    assert not list(src.glob("*.kept-*")) and not list(src.glob("*.new-*"))


def test_tested_release_ends_pass(world, capsys) -> None:
    m, pins_file, repos, tmp = world
    doc = json.loads(pins_file.read_text(encoding="utf-8"))
    doc["status"] = "tested"
    pins_file.write_text(json.dumps(doc), encoding="utf-8")
    rc = m.main(["fetch", "--src", str(tmp / "src"), "--pins", str(pins_file)])
    assert rc == 0 and capsys.readouterr().out.rstrip().endswith("NESTEGG-CODE: PASS 5")


def test_existing_copy_is_kept_whole_never_deleted(world, capsys) -> None:
    m, pins_file, repos, tmp = world
    src = tmp / "src"
    m.main(["fetch", "--src", str(src), "--pins", str(pins_file)])
    d = src / "obsidian"
    (d / "my_notes.txt").write_text("someone's work\n", encoding="utf-8")  # untracked = local change
    capsys.readouterr()
    rc = m.main(["fetch", "--src", str(src), "--pins", str(pins_file)])
    out = capsys.readouterr().out
    kept = list(src.glob("obsidian.kept-*"))
    assert rc == 2 and len(kept) == 1
    assert (kept[0] / "my_notes.txt").read_text(encoding="utf-8") == "someone's work\n"
    assert not (d / "my_notes.txt").exists() and _git("status", "--porcelain", cwd=d) == ""
    assert "WARN  obsidian: the copy that was here had local changes" in out


def test_dry_run_changes_nothing_and_never_passes(world, capsys) -> None:
    m, pins_file, repos, tmp = world
    src = tmp / "src"
    rc = m.main(["fetch", "--src", str(src), "--dry-run", "--pins", str(pins_file)])
    out = capsys.readouterr().out
    assert not src.exists() and out.count("TODO ") == 5
    assert "would be installed exactly" in out and rc == 2 and "PASS 0" in out.splitlines()[-1]


def test_missing_gh_is_a_named_fail(world, monkeypatch, capsys) -> None:
    m, pins_file, repos, tmp = world
    monkeypatch.setattr(shutil, "which", lambda *a, **k: None)
    rc = m.main(["fetch", "--src", str(tmp / "src"), "--pins", str(pins_file)])
    out = capsys.readouterr().out
    assert rc == 1 and "gh is not on PATH" in out and not (tmp / "src").exists()


def test_unreachable_repo_fails_and_leaves_the_old_copy(world, capsys) -> None:
    m, pins_file, repos, tmp = world
    src = tmp / "src"
    m.main(["fetch", "--src", str(src), "--pins", str(pins_file)])
    doc = json.loads(pins_file.read_text(encoding="utf-8"))
    doc["repos"]["sequoia"]["commit"] = "1" * 40  # not in the repo
    pins_file.write_text(json.dumps(doc), encoding="utf-8")
    capsys.readouterr()
    rc = m.main(["fetch", "--src", str(src), "--pins", str(pins_file)])
    out = capsys.readouterr().out
    assert rc == 1 and "FAIL  sequoia" in out and "the existing copy" in out
    assert _git("rev-parse", "HEAD", cwd=src / "sequoia") == repos["sequoia"]["commit"]
    assert "HOLD  release" not in out  # never a HOLD over a FAIL


def test_verify_is_read_only_and_holds_on_a_moved_or_dirty_copy(world, capsys) -> None:
    m, pins_file, repos, tmp = world
    src = tmp / "src"
    m.main(["fetch", "--src", str(src), "--pins", str(pins_file)])
    _git("checkout", "-q", "main", cwd=src / "locutus")  # a developer's clone on a newer commit
    (src / "atrium" / "README.md").write_text("edited\n", encoding="utf-8")
    capsys.readouterr()
    rc = m.main(["verify", "--src", str(src), "--pins", str(pins_file)])
    out = capsys.readouterr().out
    assert rc == 2
    assert "HOLD  locutus: at" in out and "not the installer's to change" in out
    assert "HOLD  atrium: at" in out and "local changes" in out
    assert (src / "atrium" / "README.md").read_text(encoding="utf-8") == "edited\n"
    shutil.rmtree(src / "sequoia")  # test-made copy; verify names the gap
    rc = m.main(["verify", "--src", str(src), "--pins", str(pins_file)])
    assert rc == 1 and "FAIL  sequoia" in capsys.readouterr().out


def test_offline_bundle_round_trip_and_tamper_refusal(world, monkeypatch, capsys) -> None:
    m, pins_file, repos, tmp = world
    clones = tmp / "clones"
    m.main(["fetch", "--src", str(clones), "--pins", str(pins_file)])
    out_dir = tmp / "bundle"
    capsys.readouterr()
    rc = m.main(["make-bundle", "--from", str(clones), "--out", str(out_dir), "--pins", str(pins_file)])
    out = capsys.readouterr().out
    assert rc == 0, out
    man = json.loads((out_dir / "bundle_manifest.json").read_text(encoding="utf-8"))
    assert man["release"] == "RC-test" and set(man["repos"]) == set(m.REPO_DIRS)
    for name, ent in man["repos"].items():
        assert ent["commit"] == repos[name]["commit"] and ent["sha256"] == m.sha256(out_dir / ent["bundle"])
    # install from the bundle, with no GitHub at all
    monkeypatch.setattr(shutil, "which", lambda *a, **k: None)
    dest = tmp / "fresh" / "src"
    rc = m.main(["fetch", "--src", str(dest), "--bundle", str(out_dir), "--pins", str(pins_file)])
    out = capsys.readouterr().out
    assert rc == 2 and "PASS 5" in out.splitlines()[-1], out
    for name, pin in repos.items():
        assert _git("rev-parse", "HEAD", cwd=dest / name) == pin["commit"]
    # a changed bundle file is refused, never read
    f = out_dir / "atrium.bundle"
    f.write_bytes(f.read_bytes() + b"x")
    rc = m.main(["fetch", "--src", str(tmp / "third"), "--bundle", str(out_dir), "--pins", str(pins_file)])
    out = capsys.readouterr().out
    assert rc == 1 and "does not match the manifest" in out and not (tmp / "third" / "atrium").exists()


def test_bundle_for_another_release_is_refused(world, capsys) -> None:
    m, pins_file, repos, tmp = world
    b = tmp / "b"
    b.mkdir()
    (b / "bundle_manifest.json").write_text(json.dumps({"schema": 1, "release": "RC-0", "repos": {}}), encoding="utf-8")
    rc = m.main(["fetch", "--src", str(tmp / "src"), "--bundle", str(b), "--pins", str(pins_file)])
    assert rc == 1 and "the bundle is for release 'RC-0'" in capsys.readouterr().out


def test_make_bundle_refuses_a_non_empty_folder_and_writes_no_partial_manifest(world, capsys) -> None:
    m, pins_file, repos, tmp = world
    out_dir = tmp / "b"
    out_dir.mkdir()
    (out_dir / "keep.txt").write_text("x", encoding="utf-8")
    assert m.main(["make-bundle", "--from", str(tmp), "--out", str(out_dir), "--pins", str(pins_file)]) == 1
    assert (out_dir / "keep.txt").exists() and len(list(out_dir.iterdir())) == 1
    empty = tmp / "b2"
    assert m.main(["make-bundle", "--from", str(tmp / "nothing"), "--out", str(empty), "--pins", str(pins_file)]) == 1
    assert not (empty / "bundle_manifest.json").exists()
    assert "not written" in capsys.readouterr().out


def test_no_secret_no_delete_no_global_git_config() -> None:
    src = (NESTEGG / "fetch_code.py").read_text(encoding="utf-8")
    for bad in ("rmtree", "os.remove", "unlink(", "--global", "--system", "token", "GH_TOKEN"):
        assert bad not in src, bad
    assert 'GIT_TERMINAL_PROMPT="0"' in src  # a missing sign-in is a FAIL row, never a hidden prompt


@pytest.mark.parametrize("fs,expect", [("exFAT", True), ("FAT32", True), ("", True), ("NTFS", False), ("ntfs", False), (None, False)])
def test_git_trusts_only_the_checkout_it_runs_in_on_a_volume_without_owners(tmp_path, monkeypatch, fs, expect) -> None:
    """IN-11 v4 and v6c phase 2 on E: (exFAT): git called the installer's own clone 'dubious ownership'. On a Windows
    volume that is not NTFS (or unreadable) every git call in a checkout gets a command-line safe.directory for that one
    folder; NTFS and non-Windows get nothing; a call with no checkout (clone) gets nothing; no git config is written."""
    m = _mod()
    seen: list[list[str]] = []
    monkeypatch.setattr(m, "fs_name", lambda p: fs)
    monkeypatch.setattr(m.subprocess, "run", lambda argv, **kw: seen.append(list(argv)) or subprocess.CompletedProcess(argv, 0, "", ""))
    m.git(["rev-parse", "HEAD"], cwd=tmp_path)
    flags = [a for a in seen[-1] if a.startswith("safe.directory=")]
    assert bool(flags) is expect
    if expect:
        assert flags == [f"safe.directory={tmp_path.resolve().as_posix()}"] and seen[-1][1] == "-c"
        assert "config" not in seen[-1] and "--global" not in seen[-1]
        assert "core.fsmonitor=false" in seen[-1] and f"core.hooksPath={os.devnull}" in seen[-1]   # R3b C1
    else:
        assert "core.fsmonitor=false" not in seen[-1]
    m.git(["clone", "x", "y"])
    assert not [a for a in seen[-1] if a.startswith("safe.directory=")]


def test_fs_name_is_none_off_windows() -> None:
    m = _mod()
    assert m.fs_name(Path(".")) is None and m.needs_safe_directory(Path(".")) is False
