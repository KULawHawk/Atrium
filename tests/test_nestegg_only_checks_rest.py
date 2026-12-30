"""-Only rebuilds the named parts and checks every other installed part against the code now in src (they are editable
installs, so a new pinned commit changes what they run). Real git commits, the real fetch_code bundle fetch, real venvs,
real probe, reader-host and side-env warmup runs; only pip's installs are faked (a .pth stands for `pip install -e`),
so nothing is downloaded."""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

NESTEGG = Path(__file__).resolve().parents[1] / "tools" / "nestegg"
PY = f"{sys.version_info[0]}.{sys.version_info[1]}"
TOOL_LINES = f"{'7' * 64}  setuptools-1.0.tar.gz\n{'8' * 64}  pytest-1.0.tar.gz\n"  # the kit's build and test tools


def _load(name: str, file: str):
    spec = importlib.util.spec_from_file_location(name, NESTEGG / file)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


@pytest.fixture(autouse=True)
def _keep_process_env(monkeypatch):
    for k in ("PIP_CACHE_DIR", "TEMP", "TMP", "TMPDIR", "PATH"):
        was = os.environ.get(k)
        monkeypatch.setenv(k, was or "x")
        if was is None:
            monkeypatch.delenv(k)


def _git(cwd: Path, *args: str) -> str:
    r = subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false",
                        "-c", "core.autocrlf=false", *args], cwd=cwd, capture_output=True, text=True, check=True)
    return r.stdout.strip()


def _write(base: Path, files: dict[str, str]) -> None:
    for rel, body in files.items():
        f = base / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(body, encoding="utf-8", newline="\n")


def _dist(rel: str, name: str, files: dict[str, str]) -> dict[str, str]:
    out = {f"{name}/pyproject.toml": f'[project]\nname = "{name.replace("_", "-")}"\n'}
    out.update({f"{name}/src/{rel}/{k}": v for k, v in files.items()})
    return out


HOST = '''
import json, sys
from importlib.metadata import entry_points
def main():
    ids = [sys.argv[i + 1] for i, a in enumerate(sys.argv) if a == "--lens-id"]
    problems = [p for e in entry_points(group="conclave.lenses") if e.name in ids for p in e.load()()]
    print(json.dumps({"ok": not problems, "lens_ids": ids, "prerun_problems": problems}))
    sys.exit(1 if problems else 0)
if __name__ == "__main__":
    main()
'''


def _code_v1(tmp: Path) -> dict[str, str]:
    files = {".gitignore": "__pycache__/\n"}
    files.update(_dist("conclave_lens_a", "conclave_lens_a", {"__init__.py": "def prerun():\n    return []\n"}))
    files.update(_dist("conclave_b", "conclave_b", {"__init__.py": "", "core.py": "VALUE = 1\n"}))
    files.update(_dist("conclave_c", "conclave_c", {"__init__.py": "VERSION = 1\n"}))
    files.update(_dist("conclave_lensrunner", "conclave_lensrunner", {"__init__.py": "", "reader_host.py": HOST}))
    files.update(_dist("conclave_d", "conclave_d", {
        "__init__.py": "", "worker.py": "import sys\nif __name__ == \"__main__\":\n    sys.exit(0)\n", "engine_requirements.txt": "somepkg==1.0 \\\n    --hash=sha256:" + "a" * 64 + "\n",
        "conclave_runtime_needs.toml": f'[side_env]\npython = "{PY}"\nrequirements = "engine_requirements.txt"\n'
                                       f'default_dir = "{(tmp / "side-d").as_posix()}"\nworker = "worker.py"\n'}))
    return files


BREAKS_V2 = {  # what the second commit breaks: an import (B), a reader's pre-run check (A), a side-env warmup (D)
    "conclave_b/src/conclave_b/core.py": "import not_a_real_module_b\n",
    "conclave_lens_a/src/conclave_lens_a/__init__.py": "def prerun():\n    return ['the new code wants a model that is not here']\n",
    "conclave_d/src/conclave_d/worker.py": "import sys\nif __name__ == \"__main__\":\n    sys.exit(3)\n",
    "conclave_c/src/conclave_c/__init__.py": "VERSION = 2\n",
}


class Rig:
    def __init__(self, tmp: Path, monkeypatch) -> None:
        self.tmp, self.fc, self.ip = tmp, _load("fetch_code_onlyrest", "fetch_code.py"), _load("install_parts_onlyrest", "install_parts.py")
        clones = tmp / "clones"
        for repo in self.fc.REPO_DIRS:
            (clones / repo).mkdir(parents=True)
            _git(clones / repo, "init", "-q")
            _write(clones / repo, _code_v1(tmp) if repo == "Conclave" else {"README": repo})
            _git(clones / repo, "add", "-A")
            _git(clones / repo, "commit", "-qm", "one")
        self.pins, self.bundles = {}, {}
        for n, changes in ((1, {}), (2, BREAKS_V2)):
            if changes:
                _write(clones / "Conclave", changes)
                _git(clones / "Conclave", "commit", "-qam", "two")
            self.pins[n] = {"schema": 1, "release": f"R{n}", "status": "tested", "repos": {
                r: {"repo": f"o/{r}", "commit": _git(clones / r, "rev-parse", "HEAD")} for r in self.fc.REPO_DIRS}}
            self.bundles[n] = tmp / f"bundle{n}"
            rep = self.fc.Report()
            self.fc.make_bundle(clones, self.bundles[n], self.pins[n], rep)
            assert rep.fails == 0
        self.src, self.envs = tmp / "root" / "src", tmp / "root" / "envs"
        self._fake_install(monkeypatch)

    def _fake_install(self, monkeypatch) -> None:
        m, kit = self.ip, self.tmp / "kit"
        locks = kit / "locks"
        (locks / "lists").mkdir(parents=True)
        for f in ("fetch_code.py", "child_env.py", "saved_copies.py", "saved_copies.json"):
            (kit / f).write_bytes((NESTEGG / f).read_bytes())
        names = {"A": "conclave_lens_a", "B": "conclave_b", "C": "conclave_c", "D": "conclave_d",
                 "harness_adapters": "conclave_lensrunner"}
        self.parts = [{"name": n, "repo": "Conclave", "roots": [r], "python": PY} for n, r in names.items()]
        self.parts[3]["spoke_side_env"] = {"python": PY}
        self.write_parts()
        for n in [*names, "Never"]:
            (locks / "lists" / f"{n}_py{PY}.txt").write_text("", encoding="utf-8")
        (locks / "lists" / f"D_side_py{PY}.txt").write_text("somepkg==1.0\n", encoding="utf-8")  # = the spoke's side list
        (locks / "LIST_STATUS.txt").write_text("".join(f"{n}_py{PY}.txt: empty on purpose\n" for n in [*names, "Never"]), encoding="utf-8")
        for f in ("SHA256SUMS_win_amd64.txt", "SHA256SUMS_linux_x86_64.txt", "SHA256SUMS_cu124_linux.txt",
                  "SHA256SUMS_linux_aarch64.txt", "SHA256SUMS_sdist.txt"):
            (locks / f).write_text(TOOL_LINES if f == "SHA256SUMS_sdist.txt" else "", encoding="utf-8")
        for stem, pin in (("_build_tools", "setuptools==1.0"), ("_test_tools", "pytest==1.0")):
            (locks / "lists" / f"{stem}_py{PY}.txt").write_text(pin + "\n", encoding="utf-8")
        monkeypatch.setattr(m, "HERE", kit)
        monkeypatch.setattr(m, "LOCKS", locks)
        monkeypatch.setattr(m, "base_python", lambda v: [sys.executable])
        monkeypatch.setattr(m, "has_nvidia", lambda: False)
        monkeypatch.setattr(m, "locutus_capture", lambda *a, **k: None)  # it writes a key into the real home folder
        monkeypatch.setattr(m, "build_tool_lines", lambda python: ([], []))  # locked build tools are tested in test_nestegg_parts
        real_run = m.run
        self.installs: list[str] = []

        def run(cmd, log, **k):
            c = [str(x) for x in cmd]
            if c[1:3] != ["-m", "pip"] or c[3] != "install":
                return real_run(cmd, log, **k)
            site = Path(subprocess.run([c[0], "-I", "-c", "import sysconfig;print(sysconfig.get_path('purelib'))"],
                                       capture_output=True, text=True, check=True).stdout.strip())
            self.installs.append(c[0])
            if "-r" in c:  # the side environment's hashed list
                self._meta(site, "somepkg", "1.0")
                return 0
            for d in (Path(a) for i, a in enumerate(c) if c[i - 1] == "-e"):
                (site / f"_{d.name}.pth").write_text(str(d / "src") + "\n", encoding="utf-8")
                if d.name.startswith("conclave_lens_"):
                    self._meta(site, d.name, "1.0", f"[conclave.lenses]\nfake_lens = {d.name}:prerun\n")
                    self._meta(site, "conclave_contracts", "1.0")
            return 0
        monkeypatch.setattr(m, "run", run)

    @staticmethod
    def _meta(site: Path, name: str, version: str, entry_points: str = "") -> None:
        d = site / f"{name}-{version}.dist-info"
        d.mkdir(exist_ok=True)
        (d / "METADATA").write_text(f"Metadata-Version: 2.1\nName: {name.replace('_', '-')}\nVersion: {version}\n", encoding="utf-8")
        if entry_points:
            (d / "entry_points.txt").write_text(entry_points, encoding="utf-8")

    def write_parts(self) -> None:
        (self.tmp / "kit" / "parts.json").write_text(json.dumps({"parts": self.parts, "torch": {}, "learning": {
            "aims": ["a"], "subdirs": ["inbox"]}, "lock": json.loads((NESTEGG / "parts.json").read_text(encoding="utf-8"))["lock"]}),
            encoding="utf-8")

    def fetch(self, n: int, capsys) -> None:
        rep = self.fc.Report()
        self.fc.fetch(self.src, self.pins[n], self.bundles[n], False, rep)
        out = capsys.readouterr().out
        assert rep.fails == 0, out

    def install(self, capsys, *extra: str) -> tuple[int, str]:
        rc = self.ip.main(["--src", str(self.src), "--envs", str(self.envs), *extra])
        return rc, capsys.readouterr().out

    def record(self) -> dict:
        return {e["part"]: e for e in json.loads((self.envs / "reader_envs.json").read_text(encoding="utf-8"))["readers"]}

    def kept(self, part: str) -> list[Path]:
        return sorted(self.envs.glob(f"{part}.kept-*"))


def test_two_commits_only_rebuilds_the_named_part_checks_the_rest_and_goes_back(tmp_path: Path, monkeypatch, capsys) -> None:
    rig = Rig(tmp_path, monkeypatch)
    rig.fetch(1, capsys)
    rc, out = rig.install(capsys)
    assert rc == 0 and "NESTEGG-PARTS-ONLY" not in out, out
    rig.parts.append({"name": "Never", "repo": "Conclave", "roots": ["conclave_c"], "python": PY})  # never installed
    rig.write_parts()

    # pins move to commit 2: C is named, so it is rebuilt; every other installed part runs commit 2 and is checked
    rig.fetch(2, capsys)
    assert len(list(rig.src.glob("Conclave.kept-*"))) == 1
    built = len(rig.installs)
    rc, out = rig.install(capsys, "--only", "C")
    assert rc == 1, out
    assert len(rig.installs) == built + 1 and len(rig.kept("C")) == 1  # one install: C's; no other part was rebuilt
    assert not any(rig.kept(p) for p in ("A", "B", "D", "harness_adapters"))
    assert "FAIL  B import" in out and "not_a_real_module_b" in out
    assert "FAIL  A reader host" in out and "wants a model that is not here" in out
    assert "FAIL  D side env" in out and "warmup failed with the current code" in out
    for p in ("A", "B", "D"):
        assert any(ln.startswith(f"FAIL  {p} ") and "checked only (not rebuilt)" in ln for ln in out.splitlines()), (p, out)
    assert any(ln.startswith("PASS  harness_adapters") and "checked only" in ln for ln in out.splitlines()), out
    assert any(ln.startswith("INFO  C ") and ln.endswith("rebuilt") for ln in out.splitlines())
    assert "INFO  Never" in out and "not installed: nothing to check" in out
    lines = out.rstrip().splitlines()
    assert lines[-3] == ("NESTEGG-PARTS-ONLY: rebuilt 1: C; rebuild failed 0: none; checked only 1: harness_adapters; "
                         "check failed 3: A,B,D; not installed 1: Never")
    assert lines[-2].startswith("NESTEGG-PARTS RE-RUN: FAIL parts: A,B,D;") and "-Only A,B,D" in lines[-2]
    assert "outside any part" not in lines[-2]
    assert lines[-1].startswith("NESTEGG-PARTS: FAIL ")
    assert rig.record()["A"]["status"] == "FAIL"  # LensRunner refuses the reader that broke

    # and back to commit 1: both other copies stay, and every installed part is rebuilt or checked, all good again
    rig.fetch(1, capsys)
    assert len(list(rig.src.glob("Conclave.kept-*"))) == 2
    rc, out = rig.install(capsys, "--only", "B")
    assert rc == 0, out
    assert ("NESTEGG-PARTS-ONLY: rebuilt 1: B; rebuild failed 0: none; checked only 4: A,C,D,harness_adapters; "
            "check failed 0: none; not installed 1: Never") in out
    assert len(rig.kept("C")) == 1 and len(rig.kept("B")) == 1 and not rig.kept("A")
    assert rig.record()["A"]["status"] == "PASS" and "status_before_check" not in rig.record()["A"]
    heads = {_git(d, "rev-parse", "HEAD") for d in rig.src.glob("Conclave.kept-*")}
    assert heads == {rig.pins[1]["repos"]["Conclave"]["commit"], rig.pins[2]["repos"]["Conclave"]["commit"]}


def test_a_check_that_cannot_run_is_a_fail_row(tmp_path: Path, monkeypatch, capsys) -> None:
    rig = Rig(tmp_path, monkeypatch)
    rig.fetch(1, capsys)
    assert rig.install(capsys)[0] == 0
    (rig.envs / "B" / rig.ip.VERIFIED).rename(tmp_path / "b-verified")
    (rig.envs / "B" / "adastra.json").rename(tmp_path / "b-root")            # an unfinished build
    (rig.envs / "harness_adapters").rename(rig.envs / "harness_adapters.failed-1")  # no reader host, part not in use
    (tmp_path / "side-d").rename(tmp_path / "side-d-away")                  # no side env to warm up
    (rig.src / "Conclave" / "conclave_c" / "pyproject.toml").rename(tmp_path / "c-toml")  # closure() cannot resolve C
    rc, out = rig.install(capsys, "--only", "NoSuchPart")
    assert rc == 1
    assert "not checked: " in out and "is a build that did not finish" in out
    assert "only set-aside copies are left" in out
    assert "warmup check could not run: NOT_RUN" in out
    assert "warmup could not run: " in out
    assert "FAIL  C " in out and "the check could not run (SystemExit" in out
    assert "check failed 5: A,B,C,D,harness_adapters" in out


def _rows(out: str, part: str) -> str:
    return "\n".join(ln for ln in out.splitlines() if ln.startswith(f"FAIL  {part} "))


def test_a_changed_package_list_or_model_pin_is_a_fail_and_an_unchanged_one_passes(tmp_path: Path, monkeypatch, capsys) -> None:
    rig = Rig(tmp_path, monkeypatch)
    pinned = tmp_path / "kit" / "models_pinned.json"
    pinned.write_text(json.dumps({"readers": {"A": {"models": {"m": {"revision": "one"}}}}}), encoding="utf-8")
    rig.parts[0]["models"] = [{"step": "pinned_models"}]
    rig.write_parts()
    monkeypatch.setattr(rig.ip, "models", lambda *a, **k: None)        # no model downloads in this test
    monkeypatch.setattr(rig.ip, "saved_models", lambda *a, **k: None)
    rig.fetch(1, capsys)
    assert rig.install(capsys)[0] == 0
    rc, out = rig.install(capsys, "--only", "NoSuchPart")              # nothing changed
    assert "checked only 5: A,B,C,D,harness_adapters; check failed 0: none" in out, out

    (tmp_path / "kit" / "locks" / "lists" / f"B_py{PY}.txt").write_text("# a new release's list\n", encoding="utf-8")
    (rig.src / "Conclave" / "conclave_c" / "pyproject.toml").write_text(
        '[project]\nname = "conclave-c"\ndependencies = ["requests"]\n', encoding="utf-8")
    req = rig.src / "Conclave" / "conclave_d" / "src" / "conclave_d" / "engine_requirements.txt"
    req.write_text("# same pins, new list\n" + req.read_text(encoding="utf-8"), encoding="utf-8")
    pinned.write_text(json.dumps({"readers": {"A": {"models": {"m": {"revision": "two"}}}}}), encoding="utf-8")
    rc, out = rig.install(capsys, "--only", "NoSuchPart")
    assert rc == 1
    assert "the model step must re-run" in _rows(out, "A")
    for part, what in (("B", "package list"), ("C", "in-repo closure"), ("D", "side list")):
        assert "built from a different package list than the new code (" in _rows(out, part), out
        assert f"[{what}]; add it to -Only" in _rows(out, part), out
    assert not _rows(out, "harness_adapters")
    assert "-Only A,B,C,D" in out.rstrip().splitlines()[-2]


def test_an_environment_with_no_record_of_what_it_was_built_from_is_a_fail(tmp_path: Path, monkeypatch, capsys) -> None:
    rig = Rig(tmp_path, monkeypatch)
    rig.fetch(1, capsys)
    assert rig.install(capsys)[0] == 0
    (rig.envs / "B" / rig.ip.VERIFIED).write_text('{"part": "B"}', encoding="utf-8")   # the marker an older kit wrote
    (rig.envs / "C" / rig.ip.VERIFIED).rename(tmp_path / "c-marker")                   # before the marker existed
    (rig.envs / "C" / rig.ip.BUILDING).rename(tmp_path / "c-building")
    rc, out = rig.install(capsys, "--only", "NoSuchPart")
    assert rc == 1
    for part in ("B", "C"):
        assert "built from a different package list than the new code (unknown vs " in _rows(out, part), out
    assert "check failed 2: B,C" in out


def test_a_failed_model_step_records_no_models_so_a_later_check_fails(tmp_path: Path, monkeypatch, capsys) -> None:
    rig = Rig(tmp_path, monkeypatch)
    rig.parts[0]["models"] = [{"step": "pinned_models"}]
    rig.write_parts()
    monkeypatch.setattr(rig.ip, "saved_models", lambda *a, **k: None)
    monkeypatch.setattr(rig.ip, "models",
                        lambda rep, part, *a, **k: part.get("models") and rep.row("FAIL", "A model", "download failed"))
    rig.fetch(1, capsys)
    rc, out = rig.install(capsys)
    assert rc == 1 and "download failed" in out, out
    built = json.loads((rig.envs / "A" / rig.ip.VERIFIED).read_text(encoding="utf-8"))["built_from"]
    assert "models" not in built and "package list" in built
    rc, out = rig.install(capsys, "--only", "B")
    assert rc == 1 and "model pins differ from, or are unknown for" in _rows(out, "A"), out
    assert "(unknown vs " in _rows(out, "A")


def _hashed(rig, capsys) -> Path:
    """B's list pins one package and A's pins torch, both hashed in the sdist file; everything installed."""
    locks = rig.tmp / "kit" / "locks"
    (locks / "lists" / f"B_py{PY}.txt").write_text("own==1.0\n", encoding="utf-8")
    (locks / "lists" / f"A_py{PY}.txt").write_text("torch==2.6.0\n", encoding="utf-8")
    sums = locks / "SHA256SUMS_sdist.txt"
    sums.write_text(f"{'a' * 64}  own-1.0.tar.gz\n{'c' * 64}  torch-2.6.0.tar.gz\n" + TOOL_LINES, encoding="utf-8")
    rig.fetch(1, capsys)
    rc, out = rig.install(capsys)
    assert rc == 0, out
    rc, out = rig.install(capsys, "--only", "C")
    assert rc == 0, out
    return sums


def _failed(out: str) -> str:
    return next(ln for ln in out.splitlines() if ln.startswith("NESTEGG-PARTS-ONLY:")).split("check failed ")[1]


def test_an_unrelated_hash_line_passes_and_an_own_pins_changed_hash_fails(tmp_path: Path, monkeypatch, capsys) -> None:
    rig = Rig(tmp_path, monkeypatch)
    sums = _hashed(rig, capsys)
    sums.write_text(sums.read_text(encoding="utf-8") + f"{'d' * 64}  unrelated-1.0.tar.gz\n", encoding="utf-8")
    rc, out = rig.install(capsys, "--only", "C")
    assert rc == 0 and _failed(out).startswith("0: none"), out
    sums.write_text(sums.read_text(encoding="utf-8").replace("a" * 64, "e" * 64), encoding="utf-8")
    rc, out = rig.install(capsys, "--only", "C")
    assert rc == 1 and "[hash lines]; add it to -Only" in _rows(out, "B"), out
    assert _failed(out).startswith("1: B;"), out


@pytest.mark.parametrize("case", ["missing platform file", "unreadable sdist file", "no line for a pin"])
def test_hash_lines_that_cannot_be_matched_are_a_fail_never_a_pass(tmp_path: Path, monkeypatch, capsys, case: str) -> None:
    rig = Rig(tmp_path, monkeypatch)
    sums = _hashed(rig, capsys)
    everyone = ["A", "B", "D", "harness_adapters"]
    if case == "missing platform file":
        own = sums.parent / rig.ip.SUMS_FILES[rig.ip._plat(rig.ip.WIN, None)][-1]
        own.rename(tmp_path / "away")
    elif case == "unreadable sdist file":
        sums.write_bytes(b"\xff\xfe not text\n")
    else:
        sums.write_text(f"{'c' * 64}  torch-2.6.0.tar.gz\n" + TOOL_LINES, encoding="utf-8")
        everyone = ["B"]
        marker = rig.envs / "B" / rig.ip.VERIFIED                      # a record that itself says "unknown"
        doc = json.loads(marker.read_text(encoding="utf-8"))
        doc["built_from"]["hash lines"] = ""
        marker.write_text(json.dumps(doc), encoding="utf-8")
    for _ in range(2):  # "unknown" never becomes a match by being asked twice
        rc, out = rig.install(capsys, "--only", "C")
        assert rc == 1, out
        for part in everyone:
            assert "vs unknown) [hash lines]" in _rows(out, part), (part, out)


def test_a_gpu_change_fails_a_torch_part_only(tmp_path: Path, monkeypatch, capsys) -> None:
    rig = Rig(tmp_path, monkeypatch)
    _hashed(rig, capsys)
    monkeypatch.setattr(rig.ip, "has_nvidia", lambda: True)
    rc, out = rig.install(capsys, "--only", "C")
    assert rc == 1 and "[torch build]; add it to -Only" in _rows(out, "A"), out
    assert _failed(out).startswith("1: A;"), out


@pytest.mark.parametrize("how", ["list", "root dependency", "root extra", "side list", "none"])
def test_torch_build_is_recorded_only_for_a_part_that_installs_torch(tmp_path: Path, monkeypatch, how: str) -> None:
    rig = Rig(tmp_path, monkeypatch)
    rig.ip.CFG_LOCK.update(json.loads((tmp_path / "kit" / "parts.json").read_text(encoding="utf-8")))
    src, part = tmp_path / "clones", dict(rig.parts[2])  # C
    pp = src / "Conclave" / "conclave_c" / "pyproject.toml"
    if how == "list":
        (tmp_path / "kit" / "locks" / "lists" / f"C_py{PY}.txt").write_text("torch==2.6.0\n", encoding="utf-8")
    elif how == "root dependency":
        pp.write_text('[project]\nname = "conclave-c"\ndependencies = ["torch>=2"]\n', encoding="utf-8")
    elif how == "root extra":
        pp.write_text('[project]\nname = "conclave-c"\n[project.optional-dependencies]\ngpu = ["torch"]\n', encoding="utf-8")
        part["roots"] = ["conclave_c[gpu]"]
    elif how == "side list":
        part["side_env"] = {"name": "s", "python": PY}
        (tmp_path / "kit" / "locks" / "lists" / f"_s_cli_py{PY}.txt").write_text("torch==2.6.0\n", encoding="utf-8")
    assert ("torch build" in rig.ip.built_from(part, src)) is (how != "none")


def test_a_dry_run_never_labels_a_part_as_checked(tmp_path: Path, monkeypatch, capsys) -> None:
    rig = Rig(tmp_path, monkeypatch)
    rig.fetch(1, capsys)
    assert rig.install(capsys)[0] == 0
    (rig.envs / "B" / rig.ip.VERIFIED).rename(tmp_path / "b-verified")
    (rig.envs / "B" / "adastra.json").rename(tmp_path / "b-root")            # an unfinished build: never built
    rc, out = rig.install(capsys, "--only", "C", "--dry-run")
    line = next(ln for ln in out.splitlines() if ln.startswith("NESTEGG-PARTS-ONLY:"))
    assert "checked only" not in line and "would check 3: A,D,harness_adapters; check failed 1: B" in line, out
    assert "rebuilt" not in line and "would rebuild 1: C;" in line, out
    assert "is a build that did not finish" in _rows(out, "B")


def test_an_only_rebuild_of_a_part_with_an_sdist_gets_the_locked_build_tools(tmp_path: Path, monkeypatch, capsys) -> None:
    real = _load("install_parts_tools", "install_parts.py").build_tool_lines
    rig = Rig(tmp_path, monkeypatch)
    m, locks = rig.ip, tmp_path / "kit" / "locks"
    (locks / "lists" / f"C_py{PY}.txt").write_text("srcpkg==1.0\n", encoding="utf-8")
    (locks / "lists" / f"_build_tools_py{PY}.txt").write_text("setuptools==1.0\n", encoding="utf-8")
    (locks / "SHA256SUMS_sdist.txt").write_text(f"{'a' * 64}  srcpkg-1.0.tar.gz\n{'b' * 64}  setuptools-1.0.tar.gz\n"
                                                f"{'8' * 64}  pytest-1.0.tar.gz\n", encoding="utf-8")
    monkeypatch.setattr(m, "build_tool_lines", type(real)(real.__code__, vars(m)))  # the real one, not the rig's stub
    rig.fetch(1, capsys)
    rc, out = rig.install(capsys)
    assert rc == 0, out
    fake, seen = m.run, []

    def run(cmd, log, **k):
        c = [str(x) for x in cmd]
        if c[1:4] == ["-m", "pip", "install"]:
            seen.append((c, Path(c[c.index("-r") + 1]).read_text(encoding="utf-8") if "-r" in c else ""))
        return fake(cmd, log, **k)

    monkeypatch.setattr(m, "run", run)
    rc, out = rig.install(capsys, "--only", "C")
    assert rc == 0, out
    (_, tools), (listed_cmd, listed), (source, _) = seen
    assert f"setuptools==1.0 --hash=sha256:{'b' * 64}" in tools and "--require-hashes" in seen[0][0]
    assert "srcpkg==1.0" in listed and "a" * 64 in listed and "--no-build-isolation" in listed_cmd
    assert {"--no-index", "--no-build-isolation", "--check-build-dependencies", "-e"} <= set(source)
    assert "PASS  C build tools" in out and "setuptools 1.0" in out


@pytest.mark.parametrize("source,pin,failed", [
    ("side env", "engpkg-1.0", "1: C;"),
    ("build tools", "setuptools-1.0", "4: A,B,D,harness_adapters;"),
    ("test tools", "pytest-1.0", "4: A,B,D,harness_adapters;"),
])
def test_a_re_measured_hash_of_any_list_a_part_installs_from_is_a_fail(tmp_path: Path, monkeypatch, capsys,
                                                                       source: str, pin: str, failed: str) -> None:
    rig = Rig(tmp_path, monkeypatch)
    locks = tmp_path / "kit" / "locks"
    sums = locks / "SHA256SUMS_sdist.txt"
    if source == "side env":  # only C has this side environment; its build and check are not what is under test
        rig.parts[2]["side_env"] = {"name": "eng", "python": PY}
        rig.write_parts()
        (locks / "lists" / f"_eng_cli_py{PY}.txt").write_text("engpkg==1.0\n", encoding="utf-8")
        sums.write_text(TOOL_LINES + f"{'9' * 64}  engpkg-1.0.tar.gz\n", encoding="utf-8")
        for name in ("side_envs", "side_checks"):
            real = getattr(rig.ip, name)
            monkeypatch.setattr(rig.ip, name, lambda rep, part, *a, real=real: None if part.get("side_env") else real(rep, part, *a))
    rig.fetch(1, capsys)
    rc, out = rig.install(capsys)
    assert rc == 0, out
    only = "B" if source == "side env" else "C"
    sums.write_text(sums.read_text(encoding="utf-8") + f"{'d' * 64}  unrelated-1.0.tar.gz\n", encoding="utf-8")
    rc, out = rig.install(capsys, "--only", only)
    assert rc == 0 and _failed(out).startswith("0: none"), out
    lines = sums.read_text(encoding="utf-8").splitlines()
    assert sum(ln.endswith(f"  {pin}.tar.gz") for ln in lines) == 1
    sums.write_text("".join(f"{'e' * 64}  {pin}.tar.gz\n" if ln.endswith(f"  {pin}.tar.gz") else ln + "\n" for ln in lines),
                    encoding="utf-8")
    rc, out = rig.install(capsys, "--only", only)
    assert rc == 1 and _failed(out).startswith(failed), out
    for part in failed.split(": ")[1].rstrip(";").split(","):
        assert "[hash lines]; add it to -Only" in _rows(out, part), out


@pytest.mark.parametrize("gone", ["build tools", "test tools", "side list", "a side pin's line"])
def test_a_missing_list_or_line_of_any_source_is_unknown(tmp_path: Path, monkeypatch, gone: str) -> None:
    rig = Rig(tmp_path, monkeypatch)
    rig.ip.CFG_LOCK.update(json.loads((tmp_path / "kit" / "parts.json").read_text(encoding="utf-8")))
    lists = tmp_path / "kit" / "locks" / "lists"
    part = {**rig.parts[2], "side_env": {"name": "eng", "python": PY}}
    (lists / f"_eng_cli_py{PY}.txt").write_text("pytest==1.0\n", encoding="utf-8")
    repo = tmp_path / "clones" / "Conclave"
    assert rig.ip.part_hash_lines(part, repo, {})
    if gone == "a side pin's line":
        (lists / f"_eng_cli_py{PY}.txt").write_text("nohash==1.0\n", encoding="utf-8")
    else:
        name = {"build tools": "_build_tools", "test tools": "_test_tools", "side list": "_eng_cli"}[gone]
        (lists / f"{name}_py{PY}.txt").rename(tmp_path / "away")
    assert rig.ip.part_hash_lines(part, repo, {}) is None


def test_a_part_with_its_own_test_env_does_not_install_the_test_tools(tmp_path: Path, monkeypatch) -> None:
    rig = Rig(tmp_path, monkeypatch)
    rig.ip.CFG_LOCK.update(json.loads((tmp_path / "kit" / "parts.json").read_text(encoding="utf-8")))
    part = {**rig.parts[2], "test_env": {"list": "x.txt", "roots": []}}
    lines = rig.ip.part_hash_lines(part, tmp_path / "clones" / "Conclave", {})
    assert [ln.split("==")[0] for ln in lines] == ["setuptools"]
