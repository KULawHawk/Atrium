"""Build every part's environment and prove it is complete (Nestegg phase 3; run with python -I).

Jake 11/22 12:20 AM CT: "Any packages or anything that is used, referenced, etc. needs to be
included as part of the build." So each part (parts.json) gets its own environment, its
in-repo closure, its torch pin, its side engines and its model files, and then a PROBE imports
every module of the part plus every outside package its code names. Anything missing is a FAIL
row naming it. Nothing is skipped quietly; a model file with no pin yet is a FAIL ("not pinned").

Exact versions (coordinator 11/22, reading of the same rule): every outside package comes from the
part's known-good list in locks/lists/ (measured by the package accounting thread) and is installed
with --require-hashes against locks/SHA256SUMS_*.txt, then the part's own source with --no-deps,
then `pip check`. A part with no measured list, or a package with no measured hash, is FAIL
"not locked" and is not installed from the open index.

Ported from the proven pod kit (POD_CALIB_GPU_v5.sh) to Windows and Linux.

  python -I install_parts.py --src <folder holding Conclave, locutus, sequoia, obsidian, atrium>
                             --envs <folder for environments> [--only A,B] [--dry-run]
Measured or not (coordinator 11/22): a reader (conclave_lens_*, and the engines) PASSes only on a list MATCHED to a
measured run; otherwise it installs exactly and shows HOLD "locked, not measured". A part that is not a reader
PASSes on a list resolved today only when its own tests pass under that exact locked set (the test tools come
from locks/lists/_test_tools_py<ver>.txt, hash-checked); otherwise HOLD.
With --only, the named parts are rebuilt, then every other installed part (it runs the new code too: editable installs)
gets its import probe and warmup checks, with no rebuild; the NESTEGG-PARTS-ONLY line says which was which.
Last line: NESTEGG-PARTS: PASS n | HOLD n, PASS n | FAIL n, HOLD n, PASS n (exit 0 / 2 / 1)
"""

from __future__ import annotations

import argparse
import ast
import hashlib
import importlib.util
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import time
import tomllib
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
LOCKS = HERE / "locks"
CFG_LOCK: dict = {}  # parts.json, filled by main() (side_envs reads the lock settings from it)
INSTALL_ROOT: dict = {}  # {"root": Path}, filled by main() from --root
PROBE_CFG: dict = {}  # parts.json "probe": modules no shipped code reaches, and outside names never imported on our Pythons
_pap = importlib.util.spec_from_file_location("nestegg_probe_absent_proof", HERE / "probe_absent_proof.py")
pap = importlib.util.module_from_spec(_pap)  # the proofs for Decision 117 A (probe_absent_pairs.json)
_pap.loader.exec_module(pap)
VENDORED = "conclave_vendor_obsidian"
# Decision 118: the named (part, vendored module) pairs the probe may leave unprobed
VENDORED_SKIPS: dict = json.loads((HERE / "probe_vendored_skips.json").read_text(encoding="utf-8"))
WIN = os.name == "nt"
STD = set(sys.stdlib_module_names)


def platform_key() -> str:
    """Which saved files this machine takes, from its own machine type (Decision 262: native on the PC and the Dell).
    Anything not listed in SUMS_FILES is refused by main(), never mapped to the nearest match."""
    m = platform.machine().lower()
    if WIN:
        return "win_amd64" if m in ("amd64", "x86_64") else f"windows_{m}"
    if sys.platform.startswith("linux"):
        return {"x86_64": "linux_x86_64", "amd64": "linux_x86_64", "aarch64": "linux_aarch64",
                "arm64": "linux_aarch64"}.get(m, f"linux_{m}")
    return f"{sys.platform}_{m}"


PLAT = platform_key()
# The measured hash files each machine type reads (besides SHA256SUMS_sdist.txt, which every machine reads). The first
# file is the machine's own; the Linux ARM file comes from the package accounting thread like the others.
SUMS_FILES = {"win_amd64": ("SHA256SUMS_win_amd64.txt",),
              "linux_x86_64": ("SHA256SUMS_linux_x86_64.txt", "SHA256SUMS_cu124_linux.txt"),
              "linux_aarch64": ("SHA256SUMS_linux_aarch64.txt",)}
PLAT_LABEL = {"win_amd64": "Windows", "linux_x86_64": "Linux", "linux_aarch64": "Linux ARM"}


def _plat(win: bool, plat: str | None) -> str:
    return "win_amd64" if win else (plat or PLAT)


class Report:
    def __init__(self) -> None:
        self.fails = 0
        self.holds = 0
        self.passes = 0

    def row(self, status: str, what: str, detail: str) -> None:
        if status == "FAIL":
            self.fails += 1
        if status == "PASS":
            self.passes += 1
        if status == "HOLD":  # left out on purpose until Jake decides; never reported as PASS
            self.holds += 1
        print(f"{status:<5} {what:<30} {detail}", flush=True)


# ---------------------------------------------------------------- helpers
def env_python(env: Path) -> Path:
    return env / ("Scripts/python.exe" if WIN else "bin/python")


def env_bin(env: Path, name: str) -> Path:
    return env / ("Scripts" if WIN else "bin") / (name + (".exe" if WIN else ""))


def base_python(ver: str) -> list[str] | None:
    """The interpreter for a Python version: the py launcher on Windows, pythonX.Y elsewhere."""
    cands = [["py", f"-{ver}"]] if WIN else [[f"python{ver}"]]
    for c in cands:
        try:
            r = subprocess.run(c + ["-c", "import sys; print(sys.version_info[:2])"], env=local_env(), capture_output=True, text=True)
        except OSError:
            continue
        if r.returncode == 0 and r.stdout.strip() == str(tuple(int(x) for x in ver.split("."))):
            return c
    return None


def pytest_cmd(py, noqt: list[str]) -> list:
    """A part's own tests. -v so the log names the test that was running if the process dies (IN-11 v6c: the Workbench
    run ended at 23% with no name); -p adastra_nohello so no test can open Windows Hello (guards/adastra_nohello.py)."""
    return [py, "-m", "pytest", "-v", "-p", "no:cacheprovider", "-p", "adastra_nohello", *noqt, "tests"]


# Key-named variables never reach a child (R3b IN-11 v6h B1, SEC-1/SEC-6): a part's tests and pip inherit this process's
# environment, and live_api suites at the pinned Conclave commit call the hosted API whenever the Anthropic key variable is set.
# The rule lives in child_env.py (loaded by path: this file runs with python -I), shared by every installer file, so the
# children started directly (probes, the Workbench start-up, PowerShell, git, gh) follow it too, not only pytest_env and run().
def _load_child_env():
    spec = importlib.util.spec_from_file_location("nestegg_child_env", HERE / "child_env.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


ce = _load_child_env()
KEY_LIKE = ce.KEY_LIKE
strip_key_vars = ce.strip_key_vars
child_env = ce.child_env


_MANIFEST_NAMES: dict[tuple, frozenset[str]] = {}


def manifest_env_names() -> frozenset[str]:
    """The variable NAMES models_pinned.json gives for a reader's own model folder (local_dir.env). The installer reads
    them to find the folder, so a reader's own check, run as a child, must see the same ones or the two would look in
    different places (the IN-11 v6j false OK, the other way round). An unreadable manifest names none: its own row FAILs."""
    path = HERE / "models_pinned.json"
    try:
        key = (str(path), path.stat().st_mtime_ns)
    except OSError:
        return frozenset()
    if key not in _MANIFEST_NAMES:
        names: set[str] = set()

        def walk(node) -> None:
            if isinstance(node, dict):
                ld = node.get("local_dir")
                if isinstance(ld, dict) and isinstance(ld.get("env"), str) and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", ld["env"]):
                    names.add(ld["env"])
                for v in node.values():
                    walk(v)
            elif isinstance(node, list):
                for v in node:
                    walk(v)
        try:
            walk(json.loads(path.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            names = set()
        _MANIFEST_NAMES.clear()
        _MANIFEST_NAMES[key] = frozenset(names)
    return _MANIFEST_NAMES[key]


def local_env(extra: dict[str, str] | None = None, also_names: tuple[str, ...] | list[str] = ()) -> dict[str, str]:
    """The allow-list environment for a child that needs no network and no credential (a probe, pip check, a self-test).
    ``also_names``: exact names the manifest says this one child depends on (settings_dir.env_names), nothing else."""
    return ce.child_env("local", extra, also=manifest_env_names() | frozenset(also_names))


def pytest_env(root: Path | None = None) -> dict[str, str]:
    """This process's environment plus the guard folder on PYTHONPATH (only for that child; nothing is set for the user).
    On an install volume that cannot make symlinks (exFAT) the test run's temp folder moves to the system temp folder,
    so a test that makes a symlink meets the real answer of a volume that can (IN-11 v6f: apexbridge's marker test died
    with WinError 1 on E:); where the system volume refuses too, that test fails honestly with the system's own error."""
    env = ce.no_implicit_token(strip_key_vars(dict(os.environ)))
    env["PYTHONPATH"] = os.pathsep.join(p for p in (str(HERE / "guards"), env.get("PYTHONPATH", "")) if p)
    env["PYTHONFAULTHANDLER"] = "1"  # a hard crash prints the Python stack into the log
    if root is not None and WIN and _volume_without_symlinks(root):
        sysroot = env.get("LOCALAPPDATA")
        if sysroot:
            tmp = Path(sysroot) / "Temp" / "adastra-in11-pytest"
            tmp.mkdir(parents=True, exist_ok=True)
            for k in ("TEMP", "TMP", "TMPDIR"):
                env[k] = str(tmp)
    return env


# Windows process-creation flags (winbase.h). A part's tests get their OWN hidden console and process group so a Ctrl+Break
# or Ctrl+C a test sends (the Workbench's own tests stop real child processes that way, via GenerateConsoleCtrlEvent)
# cannot reach this installer's console: IN-11 v6c and v6f both ended there with exit -1073741510 (0xC000013A) and both
# PowerShell windows dropped into the [DBG] prompt.
CREATE_NEW_PROCESS_GROUP = 0x00000200
CREATE_NO_WINDOW = 0x08000000
ISOLATED_CONSOLE = CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP


def run(cmd: list[str], log: Path, cwd: Path | None = None, env: dict | None = None, isolate: bool = False) -> int:
    """Run a command with its output appended to ``log``. ``isolate`` (Windows only): its own hidden console and process
    group, so console control events it sends cannot reach this process's console (see ISOLATED_CONSOLE)."""
    flags = ISOLATED_CONSOLE if isolate and WIN else 0
    with log.open("a", encoding="utf-8") as fh:
        fh.write("\n$ " + " ".join(map(str, cmd)) + ("   [own console]" if flags else "") + "\n")
        fh.flush()
        try:
            return subprocess.run(list(map(str, cmd)), stdout=fh, stderr=subprocess.STDOUT, cwd=cwd,
                                  env=ce.no_implicit_token(strip_key_vars(dict(os.environ) if env is None else dict(env))),
                                  **({"creationflags": flags} if flags else {})).returncode
        except OSError as exc:  # a missing program is a named FAIL upstream, never a crash
            fh.write(f"could not start: {exc}\n")
            return 127


def has_nvidia() -> bool:
    exe = shutil.which("nvidia-smi")
    return bool(exe) and subprocess.run([exe], env=local_env(), capture_output=True).returncode == 0


def free_gb(path: Path) -> float:
    path.mkdir(parents=True, exist_ok=True)
    return shutil.disk_usage(path).free / 1e9


# ---------------------------------------------------------------- in-repo closure (from the pod kit)
def _norm(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def _req_name(req: str) -> str:
    return _norm(re.split(r"[\s<>=!~;\[(]", req.strip(), maxsplit=1)[0])


def closure(repo: Path, roots: list[str]) -> list[str]:
    """pip arguments for the roots plus every in-repo distribution they depend on (editable)."""
    if roots == ["."] or (len(roots) == 1 and roots[0].startswith(".[")):
        return ["-e", str(repo) + roots[0][1:]]
    dists = {}
    for pp in sorted(repo.glob("conclave_*/pyproject.toml")):
        proj = tomllib.loads(pp.read_text(encoding="utf-8")).get("project", {})
        if proj.get("name"):
            dists[_norm(proj["name"])] = (pp.parent, proj.get("dependencies", []), proj.get("optional-dependencies", {}))
    by_dir = {d.name: n for n, (d, _, _) in dists.items()}
    todo, seen, extras = [], [], {}
    for r in roots:
        d, _, ex = r.partition("[")
        if d not in by_dir:
            raise SystemExit(f"closure: {d} is not a conclave_* distribution in {repo}")
        todo.append(by_dir[d])
        if ex:
            extras[by_dir[d]] = ex.rstrip("]")
    while todo:
        n = todo.pop(0)
        if n in seen:
            continue
        seen.append(n)
        _, deps, opt = dists[n]
        reqs = list(deps)
        for e in filter(None, extras.get(n, "").split(",")):
            reqs += opt.get(e, [])
        todo += [_req_name(q) for q in reqs if _req_name(q) in dists]
    out: list[str] = []
    for n in seen:
        out += ["-e", str(dists[n][0]) + (f"[{extras[n]}]" if n in extras else "")]
    return out


# ---------------------------------------------------------------- exact-version locks (with hashes)
def _dist_ver(fn: str) -> tuple[str, str]:
    if fn.endswith(".whl"):
        d, v = fn.split("-")[:2]
    else:
        d, v = re.sub(r"\.(tar\.gz|zip)$", "", fn).rsplit("-", 1)
    return _norm(d), v


def load_sums(win: bool, plat: str | None = None) -> dict[tuple[str, str], list[str]]:
    """(name, version) -> the measured sha256 values of the saved files for this platform (this machine's unless
    plat names another). A machine type with no entry in SUMS_FILES gets only the source files' hashes."""
    out: dict[tuple[str, str], list[str]] = {}
    for f in SUMS_FILES.get(_plat(win, plat), ()):
        out_f = LOCKS / f
        if not out_f.is_file():
            continue
        for ln in out_f.read_text(encoding="utf-8").splitlines():
            if ln.strip():
                h, fn = ln.split()
                out.setdefault(_dist_ver(fn), []).append(h)
    for f in ("SHA256SUMS_sdist.txt",):
        for ln in (LOCKS / f).read_text(encoding="utf-8").splitlines():
            if ln.strip():
                h, fn = ln.split()
                out.setdefault(_dist_ver(fn), []).append(h)
    return out


def read_list(path: Path) -> dict[str, str] | None:
    if not path.is_file():
        return None
    out = {}
    for ln in path.read_text(encoding="utf-8").splitlines():
        if "==" in ln and not ln.lstrip().startswith("#"):
            n, v = ln.strip().split("==", 1)
            out[_norm(n)] = v
    return out


def read_engine_file(path: Path) -> dict[str, str] | None:
    """A pip requirements file with exact pins (and --hash continuation lines): {name: version}, extras dropped."""
    if not path.is_file():
        return None
    out = {}
    for ln in path.read_text(encoding="utf-8").splitlines():
        ln = ln.strip()
        if not ln or ln.startswith(("#", "-", "--")) or "==" not in ln:
            continue
        req = ln.split()[0].rstrip("\\")
        n, v = req.split("==", 1)
        out[_norm(n.split("[")[0])] = v.split(";")[0].strip()
    return out


def engine_markers(path: Path) -> dict[str, str]:
    """{name: platform} for lines an engine file marks `; sys_platform == "linux"` or `"win32"`.
    Any other marker is returned as "?<marker>" so the caller can refuse it (never guessed)."""
    out = {}
    for ln in path.read_text(encoding="utf-8").splitlines():
        ln = ln.strip()
        if ln.startswith("#") or "==" not in ln or ";" not in ln:
            continue
        mk = ln.split(";", 1)[1].rstrip("\\").strip()
        m = re.fullmatch(r"""sys_platform\s*==\s*["'](linux|win32)["']""", mk)
        out[_norm(ln.split("==", 1)[0].split("[")[0])] = m.group(1) if m else f"?{mk}"
    return out


def engine_linux_only(path: Path) -> set[str]:
    """Names an engine file marks `; sys_platform == "linux"` (no Windows wheel; the Windows build leaves them out)."""
    return {n for n, p in engine_markers(path).items() if p == "linux"}


def lock_reqs(pins: dict[str, str], cfg: dict, win: bool, sums: dict,
              plat: str | None = None) -> tuple[list[str], list[str]]:
    """Requirement lines with every measured hash, and the problems that make it 'not locked'."""
    lk = cfg["lock"]
    pins = dict(pins)
    key = _plat(win, plat)
    probs: list[str] = []
    if key == "linux_aarch64":
        # These CUDA 12 builds (torch 2.6.0+cu124 and the rest) come from PyTorch's own index; no Linux ARM file of
        # them is measured or saved, and PyPI's file of the same version is the CPU build on ARM. Neither is what
        # the list measured, so the list is not locked here until it moves to torch 2.15.0 (Decision 262; PyPI,
        # CUDA 13 on ARM) after its certified-sheet comparison. Never swapped quietly.
        for n, v in sorted(pins.items()):
            if re.match(lk["cuda_local"], v.partition("+")[2]):
                probs.append(f"{n}=={v} is a CUDA build from PyTorch's own index with no measured Linux ARM file "
                             f"(PyPI's {n} {v.partition('+')[0]} is the CPU build on ARM); this list waits for its move "
                             f"to torch 2.15.0 after its certified-sheet comparison (Decision 262)")
        pins = {n: v for n, v in pins.items() if not re.match(lk["cuda_local"], v.partition("+")[2])}
    if win:
        pins = {n: v for n, v in pins.items() if not re.match(lk["linux_only"], n)}
        # a CUDA build named by a pod freeze (torch==2.6.0+cu124) is the CPU build on Windows (no NVIDIA card)
        pins = {n: (v.split("+")[0] if re.match(lk["cuda_local"], v.partition("+")[2]) else v) for n, v in pins.items()}
        for n, x in lk["windows_extras"].items():
            if n not in pins and any(t in pins for t in x["when"]):
                pins[n] = x["version"]
                if x.get("sha256"):  # a Windows-only package no Linux-measured list or saved hash file carries: its hashes live in parts.json
                    sums = {**sums, (n, x["version"]): list(x["sha256"])}
    lines = []
    locals_ = sorted({v.partition("+")[2] for v in pins.values() if re.match(lk["cuda_local"], v.partition("+")[2])})
    for tag in locals_:  # +cu124 files live only on PyTorch's own index; the hash still decides what is accepted
        lines.append(f"--extra-index-url https://download.pytorch.org/whl/{tag}")
    for n, v in sorted(pins.items()):
        hs = sums.get((n, v))
        if hs:
            lines.append(f"{n}=={v} " + " ".join(f"--hash=sha256:{h}" for h in sorted(set(hs))))
        else:
            probs.append(f"{n}=={v} has no measured hash for {PLAT_LABEL.get(key, key)}{_sums_missing(key)}")
    return lines, probs


def _sums_missing(key: str) -> str:
    own = SUMS_FILES.get(key)
    if not own:
        return f" (no hash list exists for this machine type; known: {', '.join(SUMS_FILES)})"
    return "" if (LOCKS / own[0]).is_file() else f" (locks/{own[0]} is not in this kit yet)"


def part_lock(part: dict, cfg: dict, src: Path, win: bool, gpu: bool, sums: dict) -> tuple[list[str], list[str]]:
    pins = read_list(LOCKS / "lists" / f"{part['name']}_py{part['python']}.txt")
    if pins is None:
        return [], [f"no known-good list measured yet (locks/lists/{part['name']}_py{part['python']}.txt)"]
    probs = []
    for a in part.get("add", []):
        want = a.split("==")[1] if "==" in a else None
        if _req_name(a) not in pins or (want and pins[_req_name(a)] != want):
            probs.append(f"parts.json adds {a}, the known-good list has {pins.get(_req_name(a), 'nothing')}")
    tor = cfg["torch"].get(part.get("torch", ""))
    for t in tor["pins"] if tor else []:
        n, v = t.split("==")
        if pins.get(n, "").split("+")[0] != v:
            probs.append(f"parts.json pins {t}, the known-good list has {pins.get(n, 'nothing')}")
    if win and gpu and "torch" in pins:  # the CPU build would run, but it is not what a GPU PC should get
        probs.append("CUDA torch for Windows has no measured hash yet (only the CPU build is measured)")
    if part.get("gate3"):
        f = src / cfg["gate3_constraints"]["file"]
        names = {_norm(x) for x in cfg["gate3_constraints"]["names"]}
        g = read_list(f)
        if g is None:
            probs.append(f"constraints file missing: {f}")
        else:
            probs += [f"gate-3 constraint {n}=={g[n]}, the known-good list has {pins.get(n, 'nothing')}"
                      for n in sorted(names & set(g) & set(pins)) if pins[n] != g[n]]  # a constraint only binds what is installed
    lines, more = lock_reqs(pins, cfg, win, sums)
    return lines, probs + more


def is_reader(part: dict) -> bool:
    """Anything whose output was or will be calibrated: the lens spokes."""
    return part["roots"][0].startswith("conclave_lens_")  # the part's own spoke; a lens it carries does not make it one


def _all_skipped(log: Path, mark: int) -> bool:
    """True when this run's pytest summary line reports skipped tests and no passed ones (exit 0, nothing proven)."""
    try:
        text = log.read_bytes()[mark:].decode("utf-8", errors="replace")
    except OSError:
        return False
    summary = [ln for ln in text.splitlines() if re.match(r"^=+ .*\b(skipped|passed|failed|error)", ln) and " in " in ln]
    return bool(summary) and "skipped" in summary[-1] and "passed" not in summary[-1]


def own_tests(rep: Report, part: dict, repo: Path, py: Path, envs: Path, log: Path, done: str, status: str) -> None:
    """A part that is not a reader is measured by its own tests passing under the exact locked set."""
    name = part["name"]

    def drop_env() -> None:  # an early return must not leave this run's scratch test env behind
        if part.get("test_env"):
            _drop_test_env(rep, name, envs, name)

    if part.get("test_env"):
        py = _test_env(rep, part, repo, envs, log, done, status)
        if py is None:
            return
        tools = {}  # the test environment is a full locked environment of its own, test tools included
    else:
        tools = read_list(LOCKS / "lists" / f"_test_tools_py{part['python']}.txt")
    if tools is None:
        rep.row("HOLD", name, f"{done}; {status}; its own tests not run under this set yet (no locked test-tools list)")
        return
    lines, probs = lock_reqs(tools, CFG_LOCK, WIN, load_sums(WIN)) if tools else ([], [])
    if probs or locked_install(py, lines, envs / "_logs" / f"{name}.testtools.txt", log):
        rep.row("HOLD", name, f"{done}; {status}; test tools could not be installed locked ({'; '.join(probs) or 'see ' + str(log)})")
        drop_env()
        return
    # the part's own spoke's tests; a spoke it carries (a lens, a plugin) is proven by its own part
    dirs = [repo / "tests"] if part["roots"][0].startswith(".") else [repo / part["roots"][0].split("[")[0] / "tests"]
    dirs = [d for d in dirs if d.is_dir()]
    if not dirs:
        rep.row("HOLD", name, f"{done}; {status}; it has no tests folder to measure it by")
        drop_env()
        return
    for extra in part.get("also_runs", {}):  # spokes with no part of their own whose suite this environment also holds
        d = repo / extra / "tests"
        if not d.is_dir():
            rep.row("FAIL", name, f"{done}; {status}; also_runs names {extra}, which has no tests folder in {repo}")
            drop_env()
            return
        dirs.append(d)
    # test files that need other pins than the rest (the Workbench's share tests) run in a second small test environment:
    # left out of the main run and run there, so each test runs in exactly one of the two
    share = part.get("share_test_env")
    apart = [t for t in share["tests"] if (dirs[0].parent / t).is_file()] if share else []
    runs = [(py, d, [f"--ignore={t}" for t in apart if d == dirs[0]] + ["tests"]) for d in dirs]
    if apart:
        share_py = _test_env(rep, part, repo, envs, log, done, status, te=share, tag="share-test")
        if share_py is None:  # nothing runs, so the main test env made above goes too (_test_env clears its own failures)
            drop_env()
            return
        runs.append((share_py, dirs[0], apart))
    own = read_list(LOCKS / "lists" / f"{name}_py{part['python']}.txt") or {}
    noqt = [] if {"pyside6", "pyqt5", "pyqt6"} & set(own) else ["-p", "no:pytest-qt"]  # pytest-qt aborts without a Qt binding
    rc = 0
    suites = []
    failed = []
    for run_py, d, targets in runs:  # from the project folder, as its own CI runs them (its pytest settings and import paths apply)
        mark = log.stat().st_size if log.is_file() else 0
        one = run(pytest_cmd(run_py, noqt)[:-1] + targets, log, cwd=d.parent, env=pytest_env(envs.parent), isolate=True)  # every suite runs: one failure never hides the next
        if one == 0 and _all_skipped(log, mark):  # pytest exits 0 when every test skipped: nothing was shown to pass
            rep.row("FAIL", name, f"{done}; {status}; the tests of {d.parent.name} all skipped, none passed (see {log})")
            return
        if one:
            failed.append(d.parent.name)
        rc = rc or one
        suites.append(d.parent.name + (" share tests" if run_py != py else ""))
    where = "its locked test environment" if part.get("test_env") else "this exact set"
    if part.get("test_env"):
        for stem in (name, f"{name}-share"):  # the main test env, and the share tests' own when this run made one
            _drop_test_env(rep, name, envs, stem)
    if rc == 0:
        rep.row("PASS", name, f"{done}; {status}; its own tests pass under {where}" + (f" ({len(suites)} suites: {', '.join(suites)})" if len(suites) > 1 else ""))
    else:
        rep.row("FAIL", name, f"{done}; its own tests fail under {where} (exit {rc}; failing: {', '.join(failed)}; see {log})")


def _drop_test_env(rep: Report, part_name: str, envs: Path, name: str) -> None:
    """After the test run: remove the scratch folder <name>-test if this installer made it, or keep it on request."""
    if (envs / f"{name}-test" / TEST_ENV_MARK).is_file():
        if KEEP_TEST_ENV["on"]:  # asked for with --keep-test-env (Jake's rebuild launcher): the locked test env stays for the PC test kit
            rep.row("INFO", part_name, f"its locked test environment is kept at {envs / f'{name}-test'} (--keep-test-env); nothing else is kept or removed")
        else:
            shutil.rmtree(envs / f"{name}-test", ignore_errors=True)  # used only for the proof; never left installed (Decision 50 A)


TEST_ENV_MARK = "adastra_scratch_test_env.json"  # Decision 50 A: names a scratch test folder this installer made
KEEP_TEST_ENV = {"on": False}  # --keep-test-env: skip ONLY the removal of the scratch test folder this run made (default: removed, Decision 50 A)


def _test_env(rep: Report, part: dict, repo: Path, envs: Path, log: Path, done: str, status: str,
              te: dict | None = None, tag: str = "test") -> Path | None:
    """Some parts' tests need packages the installed part must not carry (e.g. a sibling's conflicting pin), so
    they run in a separate locked environment, built only for the test run and deleted after it."""
    name, te = part["name"], te or part["test_env"]
    pins = read_list(LOCKS / "lists" / te["list"])
    lines, probs = lock_reqs(pins, CFG_LOCK, WIN, load_sums(WIN)) if pins is not None else ([], [f"no list {te['list']}"])
    if probs:
        rep.row("HOLD", name, f"{done}; {status}; its test environment is not locked ({'; '.join(probs)})")
        return None
    env = envs / f"{name}-{tag}"
    if env.exists() and not (env / TEST_ENV_MARK).is_file():  # Decision 50 A: only a folder this installer made is removed
        rep.row("HOLD", name, f"{done}; {status}; {env} already exists and was not made by this installer; left untouched")
        return None
    if env.exists():  # an earlier run's own scratch test folder: set aside, never removed (SEC-8, Decision 50 A: same run only)
        aside = env.with_name(f"{env.name}.kept-{time.strftime('%Y%m%d-%H%M%S')}")
        try:
            env.rename(aside)
        except OSError as exc:
            rep.row("HOLD", name, f"{done}; {status}; an earlier run's test folder {env} could not be set aside ({exc.strerror or exc}; close any program using it)")
            return None
        rep.row("INFO", name, f"an earlier run's scratch test folder is kept at {aside.name} (nothing deleted)")
    base = base_python(part["python"])
    if base is None or run(base + ["-m", "venv", env], log):
        rep.row("HOLD", name, f"{done}; {status}; could not create its test environment (see {log})")
        return None
    try:
        (env / TEST_ENV_MARK).write_text(json.dumps({"part": name, "scratch_test_env": True}) + "\n", encoding="utf-8")
    except OSError as exc:
        rep.row("HOLD", name, f"{done}; {status}; could not mark its test environment ({exc})")
        return None
    py = env_python(env)
    step, why = install_with_source(py, part["python"], lines, envs / "_logs" / f"{name}.{tag}env.txt",
                                    closure(repo, te["roots"]), log)
    if step:
        rep.row("FAIL", name, f"{done}; its locked test environment could not be installed: {why} (see {log})")
        shutil.rmtree(env, ignore_errors=True)
        return None
    chk = subprocess.run([py, "-m", "pip", "check"], env=local_env(), capture_output=True, text=True)
    if chk.returncode:
        rep.row("FAIL", name, f"{done}; its test environment fails pip check: {(chk.stdout or chk.stderr).strip()[:200]}")
        shutil.rmtree(env, ignore_errors=True)
        return None
    return py


def list_is_measured(status: str) -> bool:
    """README rule 5: a reader's list PASSes when it is MATCHED or MEASURED; the two are EQUIVALENT for passing
    (Jake 11/23 10:13 PM CT, Decision 80: "Yes and make sure it's clear they're the equivalent"). LIST_STATUS.txt writes them as
    MATCHED (copied from a measured pod freeze) and "MEASURED in proof run <run> ... this list equals that run's freeze
    exactly". MEASURED counts only in that full form, so a hedged status ("MEASURED?", "MEASURED, partly") never
    passes. An empty list on purpose has nothing to measure. Anything else (resolved today, kit recipe) is not
    measured."""
    if status.startswith(("MATCHED", "empty on purpose")):
        return True
    return status.startswith("MEASURED in proof run ") and "this list equals that run's freeze exactly" in status


# Every measurement in LIST_STATUS.txt today was taken on x86 (the pod runs, e.g. 20261122-shard3); the PC passes on
# them by README rule 5. A measured list counts on another machine type only after a run there measures it (reviewer 3
# F1, Decision 262): on the Dell it is HOLD, never PASS "list measured".
MEASURED_ON = ("linux_x86_64", "win_amd64")


def measured_here(status: str) -> bool:
    return list_is_measured(status) and (PLAT in MEASURED_ON or status.startswith("empty on purpose"))


def not_measured_here(status: str) -> str:
    return f"list measured on x86 only ({status.split('(')[0].strip()}), not on {PLAT}: a run on this machine type must measure it"


def list_status(name: str) -> str:
    for ln in (LOCKS / "LIST_STATUS.txt").read_text(encoding="utf-8").splitlines():
        if ln.startswith(name + ":"):
            return ln.split(":", 1)[1].strip()
    return "no status recorded"


def _saved_copies():
    """saved_copies.py loaded by path (python -I does not put this folder on sys.path)."""
    import importlib.util
    spec = importlib.util.spec_from_file_location("nestegg_saved_copies", HERE / "saved_copies.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def saved_file_names() -> dict[str, str]:
    """sha256 -> saved file name, from every SHA256SUMS file (the names pip needs in a wheelhouse)."""
    out: dict[str, str] = {}
    for f in sorted(LOCKS.glob("SHA256SUMS_*.txt")):
        for ln in f.read_text(encoding="utf-8").splitlines():
            if ln.strip():
                h, fn = ln.split()
                out[h] = fn
    return out


HOME_GAPS: list[str] = []  # files placed this run whose home copy could not be made (option A fallback refused)


TLS_SAID: set[str] = set()  # the verifier line and each refused host are said once per run


def _saved_say(m: str, fh) -> None:
    """Every saved-copy line goes to the part's log; a copy whose bytes changed is also a WARN row on screen
    (Jake's no-silent-failure rule): the install still goes on from the next copy, but nobody misses it."""
    fh.write(m + "\n")
    if "home copy: not made" in m:  # the install goes on, but a file without its home copy is never quiet (HR14)
        HOME_GAPS.append(m[6:].split()[0])
        print(f"{'FAIL':<5} {'home copy':<30} {m[6:].strip()}", flush=True)
    elif m.startswith("WARN"):
        print(f"{'WARN':<5} {'saved copy changed':<30} {m[6:].strip()}", flush=True)
    elif m.startswith("INFO  TLS verifier") and m not in TLS_SAID:
        TLS_SAID.add(m)
        print(f"{'INFO':<5} {'TLS verifier':<30} {m[6:].split('verifier', 1)[1].strip()}", flush=True)
    elif m.startswith("FAIL") and "certificate verifier not loaded: " in m:
        why = m.split("certificate verifier not loaded: ", 1)[1].strip()
        if why not in TLS_SAID:  # once per run; every file's row is in the part's log
            TLS_SAID.add(why)
            print(f"{'FAIL':<5} {'TLS verifier':<30} certificate verifier not loaded: {why}", flush=True)
    elif m.startswith("FAIL") and "certificate not verified: host " in m:
        host = m.split("certificate not verified: host ", 1)[1].split()[0]
        if host not in TLS_SAID:  # one row per host on screen; every file's row is in the part's log
            TLS_SAID.add(host)
            print(f"{'FAIL':<5} {'TLS ' + host:<30} {m[6:].strip()}", flush=True)


def target_tags(py: Path) -> list[str] | None:
    """The wheel tags the environment's OWN interpreter accepts, best first (pip's vendored packaging, so nothing
    extra is installed). None if they cannot be read: the saved copies are then not used for that environment."""
    try:
        r = subprocess.run([str(py), "-I", "-c", "from pip._vendor.packaging.tags import sys_tags\n"
                            "print('\\n'.join(str(t) for t in sys_tags()))"], env=local_env(), capture_output=True, text=True)
    except OSError:
        return None
    tags = [t.strip() for t in r.stdout.splitlines() if t.strip()] if r.returncode == 0 else []
    return tags or None


def wheel_rank(fn: str, rank: dict[str, int]) -> int | None:
    """Where a file stands in the interpreter's tag order (lower is better); None if that interpreter cannot use it.
    A wheel's tags are py-abi-plat, each part possibly dotted (py2.py3); an sdist ranks after every wheel."""
    if not fn.endswith(".whl"):
        return len(rank) if fn.endswith((".tar.gz", ".zip")) else None
    parts = fn[:-4].split("-")
    if len(parts) < 5:
        return None
    pys, abis, plats = parts[-3].split("."), parts[-2].split("."), parts[-1].split(".")
    got = [rank[f"{a}-{b}-{c}"] for a in pys for b in abis for c in plats if f"{a}-{b}-{c}" in rank]
    return min(got) if got else None


def saved_wheelhouse(lines: list[str], wheelhouse: Path, log: Path, py: Path) -> tuple[Path | None, bool]:
    """Decision 30 A: take each locked file from the saved copies first (home, then the private release), into a
    wheelhouse with its real name. Returns (wheelhouse or None, every file found). Files not found come from the
    original index inside pip, still under --require-hashes; nothing is ever taken without its measured hash.
    Per requirement the file taken is the one the environment's own Python accepts best (its tags, read from that
    interpreter): the lists carry every platform's files, and a file built for another Python (cp312 for a 3.13
    environment, PC install 11/23 11:03 PM CT) must never be the only copy offered to pip with --no-index.
    A requirement with no usable saved file counts as not found, so pip may still reach the index for it."""
    sc = _saved_copies()
    cfg = sc.load_config()
    locs = [loc for loc in cfg["locations"] if loc["kind"] != "origin"]
    root = INSTALL_ROOT.get("root") or wheelhouse.parent
    if not sc.usable(locs, root):
        return None, False
    tags = target_tags(py)
    if tags is None:
        with log.open("a", encoding="utf-8") as fh:
            fh.write(f"saved copies not used: the wheel tags of {py} could not be read\n")
        return None, False
    rank = {t: i for i, t in enumerate(tags)}
    names = saved_file_names()
    want: dict[str, str] = {}
    for ln in lines:
        hs = re.findall(r"--hash=sha256:([0-9a-f]{64})", ln)
        fits = sorted((r, h) for h in hs if h in names and (r := wheel_rank(names[h], rank)) is not None)
        if fits:
            want[fits[0][1]] = names[fits[0][1]]  # the best file this interpreter accepts; one per requirement
    found = 0
    with log.open("a", encoding="utf-8") as fh:
        for h, fn in sorted(want.items()):
            src = sc.fetch(h, None, fn, wheelhouse / fn, {"locations": locs}, root, say=lambda m: _saved_say(m, fh))
            found += src is not None
            fh.write(f"saved copy: {fn} <- {src or 'not in any saved copy (original index, hash-checked)'}\n")
    req_lines = [ln for ln in lines if not ln.startswith("--")]
    return wheelhouse, found == len(req_lines) and found == len(want)


def locked_install(py: Path, lines: list[str], lockfile: Path, log: Path, no_isolation: bool = False) -> int:
    """no_isolation: a source file in the list is built with the locked build tools already in the environment, so
    pip fetches no build backend of its own (an isolated build would take one from the index, unhashed)."""
    if not lines:  # a part with no outside packages (an empty known-good list)
        return 0
    lockfile.write_text("\n".join(lines) + "\n", encoding="utf-8")
    wh, complete = saved_wheelhouse(lines, lockfile.parent.parent / "_wheelhouse", log, py)
    extra = (["--no-index"] if complete else []) + (["--find-links", str(wh)] if wh else [])
    if no_isolation:
        extra = ["--no-build-isolation", *extra]
    return run([py, "-m", "pip", "install", "--require-hashes", "--no-deps", *extra, "-r", lockfile], log)


# ---------------------------------------------------------------- building the parts' own source (SET-10/14)
def build_tool_lines(python: str) -> tuple[list[str], list[str]]:
    """The locked, hashed build tools for this Python (locks/lists/_build_tools_py<python>.txt): what every in-repo
    pyproject's [build-system] requires (setuptools, wheel) plus packaging, which wheel needs."""
    pins = read_list(LOCKS / "lists" / f"_build_tools_py{python}.txt")
    if not pins:
        return [], [f"no build tools list (locks/lists/_build_tools_py{python}.txt)"]
    return lock_reqs(pins, CFG_LOCK, WIN, load_sums(WIN))


def _line_pins(lines: list[str]) -> dict[str, str]:
    return {_norm(ln.split("==", 1)[0]): ln.split("==", 1)[1].split()[0] for ln in lines if not ln.startswith("--")}


def install_with_source(py: Path, python: str, lines: list[str], lockfile: Path, source: list[str],
                        log: Path) -> tuple[str, str]:
    """The locked build tools, then the locked list, then the parts' own source with NO build isolation and no index,
    so nothing is fetched to build it. A build tool the list does not carry is removed again afterwards, so the
    environment holds what its list declares. Returns (which step failed: "", "tools", "list", "source" or
    "cleanup"; the detail)."""
    tools, probs = build_tool_lines(python)
    if probs:
        return "tools", "the build tools are not locked: " + "; ".join(probs)
    if locked_install(py, tools, lockfile.with_name(lockfile.stem + ".buildtools.txt"), log):
        return "tools", "the locked build tools could not be installed"
    if locked_install(py, lines, lockfile, log, no_isolation=True):
        return "list", "locked install failed"
    if run([py, "-m", "pip", "install", "--no-deps", "--no-index", "--no-build-isolation",
            "--check-build-dependencies", *source], log):
        return "source", "installing the part's own source failed"
    have = _line_pins(lines)
    wanted = _line_pins(tools)
    extra = sorted(n for n in wanted if n not in have)
    if extra and run([py, "-m", "pip", "uninstall", "-y", *extra], log):
        return "cleanup", f"the build tools not in the part's list ({', '.join(extra)}) could not be removed"
    return "", ", ".join(f"{n} {have.get(n, wanted[n])}" for n in sorted(wanted))


# ---------------------------------------------------------------- what the code imports (for the probe)
def _modname(f: Path, base: Path, d: Path) -> str:
    rel = f.relative_to(base if f.is_relative_to(base) else d).with_suffix("").parts
    return ".".join(rel[:-1] if rel[-1] == "__init__" else rel)


def _not_reached(mod: str, skip_mods: tuple[str, ...]) -> bool:
    return any(mod == k or mod.startswith(k + ".") for k in skip_mods)


def scan_imports(dirs: list[Path], local: set[str], skip: tuple[str, ...] = (),
                 skip_mods: tuple[str, ...] = ()) -> tuple[list[str], list[str]]:
    """Packages of the part, and every outside top-level module its non-test code imports."""
    pkgs, mods = [], set()
    for d in dirs:
        base = d / "src" if (d / "src").is_dir() else d
        pkgs += [c.name for c in base.iterdir() if c.is_dir() and (c / "__init__.py").exists()
                 and c.name not in ("tests", "test", "scripts", "docs")]
        # a src-layout distribution installs only src/: tools/ and other loose scripts next to it never reach the env
        for f in base.rglob("*.py"):
            rel = f.relative_to(d).parts
            local.add(f.stem)  # a flat-script part imports its sibling files by name
            if any(p in ("tests", "test", "docs", "scripts") or p.startswith(".") for p in rel) or f.name.startswith("test_") \
                    or f.name in ("conftest.py",) or "test_support" in f.name \
                    or any(f.relative_to(d).as_posix().startswith(k) for k in skip) \
                    or _not_reached(_modname(f, base, d), skip_mods):
                continue
            try:
                tree = ast.parse(f.read_text(encoding="utf-8", errors="replace"))
            except SyntaxError:
                continue
            for n in ast.walk(tree):
                if isinstance(n, ast.Import):
                    mods |= {a.name.split(".")[0] for a in n.names}
                elif isinstance(n, ast.ImportFrom) and n.level == 0 and n.module:
                    mods.add(n.module.split(".")[0])
    third = sorted(m for m in mods if m not in STD and m not in local and m not in pkgs and m != "__future__")
    return sorted(set(pkgs)), third


PROBE = r'''
import importlib, json, pkgutil, sys
pkgs, third = sys.argv[1].split(","), sys.argv[2].split(",")
skip = tuple(filter(None, sys.argv[3].split(","))) if len(sys.argv) > 3 else ()
bad = {}
for p in filter(None, pkgs):
    try:
        m = importlib.import_module(p)
    except BaseException as e:
        bad[p] = f"{type(e).__name__}: {e}"[:200]; continue
    for mi in pkgutil.walk_packages(getattr(m, "__path__", []), p + "."):
        if ".tests" in mi.name or mi.name.endswith("__main__") or any(mi.name == k or mi.name.startswith(k + ".") for k in skip):
            continue
        try:
            importlib.import_module(mi.name)
        except BaseException as e:
            bad[mi.name] = f"{type(e).__name__}: {e}"[:200]
for t in filter(None, third):
    try:
        importlib.import_module(t)
    except BaseException as e:
        bad[t] = f"{type(e).__name__}: {e}"[:200]
print(json.dumps(bad))
'''


# ---------------------------------------------------------------- one part
def build_part(rep: Report, part: dict, cfg: dict, src: Path, envs: Path, dry: bool, gpu: bool, local: set[str],
               sums: dict | None = None) -> None:
    name = part["name"]
    repo = src / part["repo"]
    env = envs / name
    log = envs / "_logs" / f"{name}.log"
    if not repo.is_dir():
        rep.row("FAIL", name, f"source folder missing: {repo}")
        return
    tor = cfg["torch"].get(part.get("torch", ""), None)
    lines, probs = part_lock(part, cfg, src, WIN, gpu, sums if sums is not None else load_sums(WIN))
    for p in probs:
        rep.row("FAIL", f"{name} not locked", p)
    if dry:
        rep.row("TODO", name, f"Python {part['python']}, {' '.join(part['roots'])}"
                + (f", {' '.join(tor['pins'])}" if tor else "") + (f", +{','.join(part.get('add', []))}" if part.get("add") else ""))
        return
    if probs:
        return  # never installed from the open index
    log.parent.mkdir(parents=True, exist_ok=True)
    need = part.get("free_gb", 5)
    if free_gb(envs) < need:
        rep.row("FAIL", name, f"needs {need} GB free in {envs}, has {free_gb(envs):.1f}; refusing to start")
        return
    base = base_python(part["python"])
    if not base:
        rep.row("FAIL", name, f"Python {part['python']} not found (phase 1 installs it)")
        return
    # SET-11: the working environment is set aside (kept under a dated name, never deleted) and the new one is built at
    # the real path (a venv's launchers hold their own path, so it is not built elsewhere and moved). It stays only if
    # its own verdict and import probe pass; otherwise the previous one is put back and the failed build is kept beside.
    leftover_copies(rep, name, env)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    # An environment counts as a working copy only if it carries VERIFIED, written after its verdict and probe
    # passed. Every build writes BUILDING first, before the venv exists, so (reviewer 3 on #72, round 2):
    #   VERIFIED                         -> .kept-        (restorable, the last known working copy)
    #   BUILDING only                    -> .unfinished-  (a build a crash interrupted; never restored)
    #   neither, but adastra.json        -> .legacy-      (built before this check existed; restorable, "not verified")
    #   neither, no adastra.json         -> .unfinished-  (never restored)
    aside = None
    if env.exists():
        kind = "kept" if (env / VERIFIED).is_file() else "unfinished" if (env / BUILDING).is_file() \
            else "legacy" if (env / "adastra.json").is_file() else "unfinished"
        aside = env.with_name(f"{name}.{kind}-{stamp}")
        try:
            env.rename(aside)
        except OSError as e:
            rep.row("FAIL", name, f"could not set the existing environment aside ({e}); close any program using {env}, "
                    "then run again. Nothing was changed")
            return
    BUILT_FROM.pop(name, None)
    ok = _build_env(rep, part, src, envs, env, log, base, lines, repo, local, stamp)
    if ok:
        try:
            (env / VERIFIED).write_text(json.dumps({"verified": stamp, "part": name,
                                                    "built_from": BUILT_FROM.pop(name, {})}) + "\n", encoding="utf-8")
        except OSError as e:
            rep.row("FAIL", f"{name} verified marker", f"the new build passed but {env / VERIFIED} could not be "
                    f"written ({e}), so it cannot be counted as a working copy")
            ok = False
    if ok:
        if aside and aside.name.startswith(f"{name}.kept-"):
            rep.row("INFO", f"{name} kept", f"the previous environment is kept at {aside} (last known working copy; "
                    "delete it yourself when you no longer want it)")
        elif aside and aside.name.startswith(f"{name}.legacy-"):
            rep.row("INFO", f"{name} set aside", f"the previous environment was built before this check existed; kept, "
                    f"not verified, at {aside}")
        elif aside:
            rep.row("INFO", f"{name} set aside", f"the previous environment was a build that did not finish; kept, "
                    f"never verified, at {aside}")
        return
    if not aside and not list(envs.glob(f"{name}.kept-*")) and not list(envs.glob(f"{name}.legacy-*")):
        return  # a first install that failed: its FAIL rows already say so; nothing to put back
    failed = env.with_name(f"{name}.failed-{stamp}")
    # put back: the newest verified kept copy, else the newest pre-check (.legacy-) environment from ANY run (a crash
    # in an earlier rebuild must not strand the working legacy copy; reviewer 3 on #72), else nothing
    good = sorted(k for k in envs.glob(f"{name}.kept-*") if (k / VERIFIED).is_file())
    olds = sorted(k for k in envs.glob(f"{name}.legacy-*") if k.is_dir())
    legacy = not good and bool(olds)
    if legacy:
        good = [olds[-1]]
    try:
        if env.exists():
            env.rename(failed)
        if good:
            good[-1].rename(env)
    except OSError as e:
        rep.row("FAIL", f"{name} restore", f"the new build did not pass and putting the last working copy back failed "
                f"({e}). Close any program using these folders and move {good[-1] if good else 'nothing'} back by hand, "
                "or run again")
        return
    if legacy:
        rep.row("WARN", f"{name} restored", f"the new build did not pass, so the previous environment ({good[-1].name}) is "
                f"put back, not verified (it was built before this check existed), at {env}; the failed build is kept "
                f"at {failed}")
    elif good:
        rep.row("WARN", f"{name} restored", f"the new build did not pass, so the last verified working copy "
                f"({good[-1].name}) is back in use at {env}; the failed build is kept at {failed}")
    else:
        rep.row("FAIL", f"{name} no working copy", f"the new build did not pass and there is no verified working copy to "
                f"put back, so {name} is not installed now. The failed build is at {failed}"
                + (f"; the earlier, never-verified environment is at {aside}" if aside else ""))

def _build_env(rep: Report, part: dict, src: Path, envs: Path, env: Path, log: Path, base: list[str], lines: list[str],
               repo: Path, local: set[str], stamp: str = "") -> bool:
    """Build one part's environment at `env`; True when its own verdict and import probe have no FAIL row."""
    name = part["name"]
    try:  # written before the venv exists: an environment holding only this marker is a build that did not finish
        env.mkdir(parents=True, exist_ok=True)
        (env / BUILDING).write_text(json.dumps({"building": stamp, "part": name}) + "\n", encoding="utf-8")
    except OSError as e:
        rep.row("FAIL", f"{name} building marker", f"could not write {env / BUILDING}: {e}")
        return False
    if not env_python(env).exists() and run(base + ["-m", "venv", env], log):
        rep.row("FAIL", name, f"could not create the environment (see {log})")
        return False
    py = env_python(env)
    args = closure(repo, part["roots"])
    for r in part.get("add_repos", []):
        args += ["-e", str(src / r)]
    step, why = install_with_source(py, part["python"], lines, envs / "_logs" / f"{name}.lock.txt", args, log)
    if step:
        if step != "list":
            rep.row("FAIL", f"{name} build tools", f"{why} (see {log})")
        rep.row("FAIL", name, f"{why} (see {log})")
        return False
    build_tools_used = why
    if not model_wheels_before_check(rep, part, envs, py, log):
        return False
    chk = subprocess.run([py, "-m", "pip", "check"], env=local_env(), capture_output=True, text=True)
    if chk.returncode:
        for ln in (chk.stdout or chk.stderr).strip().splitlines():
            rep.row("FAIL", f"{name} pip check", ln)
        return False
    if not must_import(rep, part, py):
        return False
    if not share_load(rep, part, py):
        return False
    try:  # how an installed program finds the install root (learning folders etc.): <env>/adastra.json, read-only for it
        env.mkdir(parents=True, exist_ok=True)
        (env / "adastra.json").write_text(json.dumps({"install_root": str(INSTALL_ROOT.get("root") or envs.parent),
                                                      "envs": str(envs), "part": name}, indent=1) + "\n", encoding="utf-8")
    except OSError as e:
        rep.row("FAIL", f"{name} root marker", f"could not write {env / 'adastra.json'}: {e}")
        return False
    core = rep.fails  # the environment's own verdict and its import probe decide whether it replaces the old one;
    #                   a reader's unpinned model or a missing program is about the machine, not this environment
    status = list_status(f"{name}_py{part['python']}.txt")
    done = f"installed {len(lines)} locked packages (hash-checked) + its own source; pip check clean"
    if measured_here(status):
        rep.row("PASS", name, f"{done}; list measured ({status.split('(')[0].strip()}; MATCHED and MEASURED are "
                              "equivalent for passing)")
    elif is_reader(part) and list_is_measured(status):
        rep.row("HOLD", name, f"{done}; {not_measured_here(status)}")
    elif is_reader(part):
        rep.row("HOLD", name, f"{done}; locked, not measured: {status}")
    else:
        own_tests(rep, part, repo, py, envs, log, done, status)
    env_ok = rep.fails == core
    rep.row("PASS", f"{name} build tools", f"own source built with the locked, hash-checked build tools "
                                           f"({build_tools_used}), no build isolation, no index")
    before_side = rep.fails
    side_envs(rep, part, src, envs, log, py)
    before_models = rep.fails
    models(rep, part, src, repo, envs, py, log)  # before the probe: a model can be an importable package
    # what this environment was built from, for a later -Only run; a step that failed records nothing (= unknown)
    built = built_from(part, src)
    if before_models != before_side:
        built.pop("side list", None)
    if rep.fails != before_models:
        built.pop("models", None)
    BUILT_FROM[name] = built
    if part.get("harness_from"):
        harness(rep, part, envs, py, log)
    before_probe = rep.fails
    probe(rep, part, repo, py, local, log)
    env_ok = env_ok and rep.fails == before_probe
    for prog in part.get("programs", []):
        rep.row("PASS" if shutil.which(prog) else "FAIL", f"{name} needs {prog}",
                "found" if shutil.which(prog) else "not on PATH (phase 1 installs it)")
    run([py, "-m", "pip", "freeze"], envs / "_logs" / f"{name}.freeze.txt")
    return env_ok


def engine_runs(env: Path, se: dict, log: Path) -> bool:
    exe = env_bin(env, se["check"][0])
    return exe.exists() and run([exe, *se["check"][1:]], log) == 0


def side_envs(rep: Report, part: dict, src: Path, envs: Path, log: Path, py: Path) -> None:
    se = part.get("side_env")
    if se:
        label = f"{part['name']} engine"
        lst = f"_{se['name']}_cli_py{se['python']}.txt"
        pins = read_list(LOCKS / "lists" / lst)
        if pins is None:
            rep.row("FAIL", f"{label} not locked", f"no known-good list (locks/lists/{lst}); not built from the open index")
            return
        if se.get("engine_file"):  # Jake PA-2 A+: the spoke's own engine list is the one source; the saved list must equal it
            ef = src / part["repo"] / se["engine_file"]
            own = read_engine_file(ef)
            if own is None:
                rep.row("INFO", label, f"{se['engine_file']} is not in this checkout yet; building from the saved list {lst}")
            elif own != pins:
                diff = sorted(set(own.items()) ^ set(pins.items()))[:6]
                rep.row("FAIL", f"{label} not locked", f"{se['engine_file']} and the saved list {lst} disagree: {diff}")
                return
            elif bad := sorted(n for n in engine_linux_only(ef) if not re.match(CFG_LOCK["lock"]["linux_only"], n)):  # CFG_LOCK is the whole parts.json: the rule sits under "lock"
                # the spoke says Linux-only, but the Windows build would still try to install them: the two disagree
                rep.row("FAIL", f"{label} not locked", f"{se['engine_file']} marks {bad} Linux-only; the installer's "
                        f"linux_only rule ({CFG_LOCK['lock']['linux_only']}) does not leave them out on Windows")
                return
            elif extra := sorted(n for n in own if re.match(CFG_LOCK["lock"]["linux_only"], n) and n not in engine_linux_only(ef)):
                # the installer would skip them on Windows while the spoke's own setup installs them there
                rep.row("FAIL", f"{label} not locked", f"the installer's linux_only rule drops {extra} on Windows, but "
                        f"{se['engine_file']} does not mark them Linux-only")
                return
            elif odd := sorted(f"{n} ({p[1:]})" for n, p in engine_markers(ef).items() if p.startswith("?")):
                rep.row("FAIL", f"{label} not locked", f"{se['engine_file']} has markers the installer does not "
                        f"understand: {odd}; only sys_platform == \"linux\" / \"win32\" are honoured")
                return
            else:
                # honour the file's own markers: a Windows build skips "linux" lines, a Linux build skips "win32" lines
                skip = "linux" if WIN else "win32"
                gone = sorted(n for n, p in engine_markers(ef).items() if p == skip)
                pins = {n: v for n, v in pins.items() if n not in gone}
                rep.row("INFO", label, f"built from {se['engine_file']} (equals the saved list {lst}; files hash-checked; "
                        f"{len(gone)} lines marked {skip} left out on this platform)")
        missing = [p for p in se["packages"] if pins.get(_req_name(p)) != p.split("==")[1]]
        lines, probs = lock_reqs(pins, CFG_LOCK, WIN, load_sums(WIN))
        probs += [f"the engine needs {p}, the known-good list has {pins.get(_req_name(p), 'nothing')}" for p in missing]
        if probs:
            for p in probs:
                rep.row("FAIL", f"{label} not locked", p)
            return
        env = envs / f"_{se['name']}_cli"
        base = base_python(se["python"])
        if not base:
            rep.row("FAIL", label, f"Python {se['python']} not found")
            return
        if (not env_python(env).exists() and run(base + ["-m", "venv", env], log)) or \
                locked_install(env_python(env), lines, envs / "_logs" / f"_{se['name']}_cli.lock.txt", log):
            rep.row("FAIL", label, f"locked install failed (see {log})")
            return
        ok = engine_runs(env, se, log)
        st = list_status(lst)
        if not ok:
            rep.row("FAIL", label, f"{se['check'][0]} does not run ({len(lines)} locked packages, see {log})")
        elif list_is_measured(st) and PLAT in MEASURED_ON:
            rep.row("PASS", label, f"{se['check'][0]} runs ({len(lines)} locked packages); list measured")
        elif list_is_measured(st):
            rep.row("HOLD", label, f"{se['check'][0]} runs ({len(lines)} locked packages); {not_measured_here(st)}")
        else:
            rep.row("HOLD", label, f"{se['check'][0]} runs ({len(lines)} locked packages); locked, not measured: {st}")
    if part.get("spoke_side_env"):
        needs = runtime_side_env(src / part["repo"], part)
        if needs is None:
            rep.row("FAIL", f"{part['name']} side env not locked",
                    "the spoke's own script installs from the open index without hashes (a known-good list exists in locks/lists "
                    "but the script cannot take it yet); needs a hashed install in the spoke (Conclave PR)")
        else:
            build_runtime_side_env(rep, part, src / part["repo"], needs, log)


VERIFIED = "adastra_verified.json"  # written into a part's environment only after its own verdict and probe passed
BUILDING = "adastra_building.json"  # written at the START of every build, before the venv; VERIFIED outranks it


def leftover_copies(rep: Report, label: str, folder: Path) -> None:
    """Every kept, unfinished or failed copy beside `folder` is named on EVERY run, not only the run that made it
    (reviewer 3 on #70): they use disk, and nothing here deletes them (that is Jake's call)."""
    for old in sorted(folder.parent.glob(f"{folder.name}.*")):
        kind = old.name[len(folder.name) + 1:].split("-")[0]
        what = {"kept": "previous working copy, kept", "new": "unfinished build, left in place",
                "failed": "failed build, kept beside", "unfinished": "set aside, never verified",
                "legacy": "built before the verified check, kept, not verified"}.get(kind)
        if what and old.is_dir():
            rep.row("INFO", f"{label} copy", f"{old} ({what}; delete it yourself when you no longer want it)")


def runtime_side_env(repo: Path, part: dict) -> tuple[Path, dict] | None:
    """The spoke's own [side_env] table (conclave_runtime_needs.toml, read by the INSTALLER; Conclave #2941 for
    OcrPaddle): where the lens looks for its side environment and the hash-locked list to build it from."""
    for root in part["roots"]:
        for f in sorted((repo / root / "src").glob("*/conclave_runtime_needs.toml")):
            table = tomllib.loads(f.read_text(encoding="utf-8")).get("side_env")
            if table:
                return f, table
    return None


def platform_pins(path: Path, win: bool) -> dict[str, str]:
    """Exact pins of a pip requirements file that apply on this platform. Only `; sys_platform == "linux"/"win32"`
    markers are read; any other marker is a ValueError (never guessed)."""
    out: dict[str, str] = {}
    mine = "win32" if win else "linux"
    for ln in path.read_text(encoding="utf-8").splitlines():
        ln = ln.strip()
        if not ln or ln.startswith(("#", "-")) or "==" not in ln:
            continue
        req = ln.rstrip("\\").split("--hash")[0].strip()
        req, _, mk = req.partition(";")
        if mk.strip():
            m = re.fullmatch(r"""sys_platform\s*==\s*["'](linux|win32)["']""", mk.strip())
            if not m:
                raise ValueError(f"{path.name}: marker not understood: {mk.strip()}")
            if m.group(1) != mine:
                continue
        n, v = req.split("==", 1)
        out[_norm(n.split("[")[0])] = v.strip()
    return out


def side_list_problem(part: dict, req: Path, win: bool) -> str | None:
    """The side environment is built from the spoke's requirements file; the saved list is what Atrium declares for
    it. They must name the same versions on this platform, or the row says which differ."""
    lst = f"{part['name']}_side_py{part['spoke_side_env']['python']}.txt"
    path = LOCKS / "lists" / lst
    if not path.is_file():
        return f"no saved list (locks/lists/{lst})"
    try:
        declared, installed = platform_pins(path, win), platform_pins(req, win)
    except ValueError as exc:
        return str(exc)
    if win:  # the same Windows-only additions lock_reqs makes to the Linux-measured lists (colorama for tqdm)
        for n, x in CFG_LOCK.get("lock", {}).get("windows_extras", {}).items():
            if n not in declared and any(t in declared for t in x["when"]):
                declared[n] = x["version"]
    if declared == installed:
        return None
    return (f"{req.name} and the saved list {lst} disagree on {'Windows' if win else 'Linux'}: "
            f"{sorted(set(declared.items()) ^ set(installed.items()))[:6]}")


def side_warmup(vpy: Path, worker: Path, response: Path, log: Path, allow_network: bool = False) -> bool:
    """The spoke's own warmup, run by the side environment's Python. True when it exits 0."""
    net = ["--allow-network"] if allow_network else []
    return run([vpy, "-I", worker, "--op", "warmup", *net, "--response", response], log) == 0


def build_runtime_side_env(rep: Report, part: dict, repo: Path, needs: tuple[Path, dict], log: Path) -> None:
    """Build the side environment exactly as the spoke declares: a fresh CPython venv at its default folder, the
    packaged list installed with --require-hashes --no-deps, then the spoke's warmup. Never reuses a folder this
    installer did not build, and never deletes one: an old folder is named with what to do about it. A rebuild is
    made beside the one in use and switched in only after its warmup passes; the previous one is kept, dated."""
    f, se = needs
    label = f"{part['name']} side env"
    req = f.parent / se["requirements"]
    target = Path(se["default_dir"]).expanduser()
    leftover_copies(rep, label, target)
    for old in sorted(repo / r / ".paddle-env" for r in part["roots"]):
        if old.is_dir():  # built by the spoke's old script from the unhashed list; the lens refuses it since #2941
            # The lens looks in this order (side_env.SideEnvClient.discover): CONCLAVE_OCRPADDLE_SIDE_ENV_PYTHON, then
            # <spoke>\.paddle-env, then the installed folder. So this old folder is picked BEFORE the one built here,
            # and a mismatch is refused there, not skipped: the lens does not go on to try the installed folder.
            rep.row("WARN", f"{label} old folder", f"{old} was built from the old list without hashes. {part['name']} "
                    f"looks for its side environment in this order: the CONCLAVE_OCRPADDLE_SIDE_ENV_PYTHON variable, "
                    f"then this folder, then {target}. While this folder exists it is used first, and if it does not "
                    f"match the locked list the reader refuses to run, even though {target} is fine. Move this folder "
                    "aside (or delete it yourself) so the installed one is used. Left in place: the installer never "
                    "deletes it")
    if not req.is_file():
        rep.row("FAIL", label, f"{f.name} names {se['requirements']}, which is not in {f.parent}")
        return
    if problem := side_list_problem(part, req, WIN):
        rep.row("FAIL", f"{label} not locked", problem)
        return
    if target.exists() and not (target / "adastra.json").is_file():
        rep.row("FAIL", label, f"{target} already exists and was not built by this installer, so it is not reused or "
                "removed. Move or delete it yourself, then run again (the lens checks it against the locked list "
                "and refuses a mismatch)")
        return
    base = base_python(se["python"])
    if base is None:
        rep.row("FAIL", label, f"Python {se['python']} not found (phase 1 installs it)")
        return
    # SET-11: the new environment is built BESIDE the one in use, warmed up, and switched in only on PASS; the
    # previous one is kept under a dated name (SEC-8: nothing is deleted), and a failed build never replaces it.
    stamp = time.strftime("%Y%m%d-%H%M%S")
    new = target.with_name(f"{target.name}.new-{stamp}")
    vpy = env_python(new)
    worker = f.parent / se["worker"]
    pins = sum(1 for ln in req.read_text(encoding="utf-8").splitlines() if "==" in ln and not ln.lstrip().startswith("#"))
    in_use = f"; the one already at {target} stays in use" if target.exists() else ""
    if run(base + ["-m", "venv", new], log) or \
            run([vpy, "-m", "pip", "install", "--require-hashes", "--no-deps", "-r", req], log):
        rep.row("FAIL", label, f"could not build it from {se['requirements']} with --require-hashes (see {log}); "
                f"the unfinished build is left at {new}{in_use}")
        return
    (new / "adastra.json").write_text(json.dumps({"built_by": "nestegg install_parts.py", "part": part["name"],
                                                  "from": str(req), "built": stamp}, indent=1) + "\n", encoding="utf-8")
    if not side_warmup(vpy, worker, new / "warmup_response.json", log, allow_network=True):
        rep.row("FAIL", label, f"built at {new} from {se['requirements']} (hash-checked) but its warmup failed (see {log}); "
                f"not switched in{in_use}")
        return
    kept = target.with_name(f"{target.name}.kept-{stamp}") if target.exists() else None
    try:
        if kept:
            target.rename(kept)  # the last known working copy, kept (never deleted)
        try:
            new.rename(target)
        except OSError:
            if kept:
                kept.rename(target)
            raise
    except OSError as e:  # Windows refuses to rename a folder a running program holds open
        rep.row("FAIL", label, f"could not switch the new build in ({e}); close any program using {target} (a running "
                f"{part['name']} read), then run again. The new build is left at {new}{in_use}")
        return
    tpy = env_python(target)  # a venv moved to its final folder is checked again there before it counts
    if not side_warmup(tpy, worker, target / "warmup_response.json", log):
        try:
            target.rename(new)
            if kept:
                kept.rename(target)
            back = f"switched back (new build left at {new}){in_use}"
        except OSError as e:
            back = f"switching back failed too ({e}): check {target}, {new} and {kept} by hand"
        rep.row("FAIL", label, f"the new build passed its warmup but not after moving to {target}; {back} (see {log})")
        return
    rep.row("PASS" if PLAT in MEASURED_ON else "HOLD", label,
            f"built at {target} from {se['requirements']} ({pins} exact pins, --require-hashes --no-deps); "
            "warmup passed before and after the switch (paddle imports, run_check, engine built)"
            + ("" if PLAT in MEASURED_ON else f"; its pins were measured on x86 only, not on {PLAT}"))
    if kept:
        rep.row("INFO", f"{label} kept", f"the previous side environment is kept at {kept} (last known working copy; "
                "delete it yourself when you no longer want it)")
    if se.get("gpu_swap"):
        rep.row("INFO", f"{label} GPU", f"CPU build. The GPU swap to {se['gpu_swap']['add']} is not done here and has no "
                "recorded hash yet")


TORCH_FREE = r'''
import importlib, importlib.util, json, sys
mod, _, cls = sys.argv[1].partition(":")
out = {"torch_installed": importlib.util.find_spec("torch") is not None}
try:
    c = getattr(importlib.import_module(mod), cls)
    out["requires_gpu"] = c.capabilities(c.__new__(c)).requires_gpu
except Exception as e:
    out["error"] = f"{type(e).__name__}: {e}"
print(json.dumps(out))
'''


OLD_TORCH_IGNORE = {"OcrTesseract", "OcrPaddle", "PdfText", "votingengine"}  # the 11/22 torch ignores, left as they
# were: these four stay UNPROVEN (no torch_free_entry yet); every other part that ignores torch must carry an entry


# The Workbench's in-app Share (Conclave #3951) loads Obsidian's share engine lazily, on the first click, so a
# missing package would only show then. This loads all of it at install time, in the part's own environment:
# the engine entry, every outside package it reaches (some only inside functions), and the pinned name model.
SHARE_LOAD = r'''
import importlib, json, sys
from pathlib import Path
out = {}
try:
    mod, obj = sys.argv[1].split(":")
    getattr(importlib.import_module(mod), obj)
    for name in ("obsidian.dantes", "obsidian.vault", "pikepdf", "pymupdf", "PIL.Image", "pdfminer.high_level",
                 "pykeepass", "py7zr", "pytesseract", "cryptography", "argon2", "spacy", "en_core_web_sm"):
        importlib.import_module(name)
    import en_core_web_sm
    from obsidian.detect import NER_MODEL, PINNED_MODELS, Ner
    ner = Ner.load(Path(en_core_web_sm.__file__).parent / NER_MODEL, PINNED_MODELS[NER_MODEL])
    if ner is None:
        raise RuntimeError("the name model en_core_web_sm did not load (missing, or not the pinned content)")
    list(ner.entities("Jane Smith visited Boston."))
except Exception as exc:
    out["error"] = f"{type(exc).__name__}: {exc}"
print(json.dumps(out))
'''


def must_import(rep: Report, part: dict, py: Path) -> bool:
    for mod in part.get("must_import", []):  # a library the part reaches lazily (the probe may not see it in code)
        r = subprocess.run([py, "-I", "-c", f"import {mod}"], env=local_env(), capture_output=True, text=True)
        if r.returncode:
            rep.row("FAIL", f"{part['name']} import", f"{mod} does not import: {(r.stderr or '').strip().splitlines()[-1:]}")
            return False
    return True


def share_load(rep: Report, part: dict, py: Path) -> bool:
    """A part that names "share_load" (module:object) must load the whole share engine here, or FAIL by name."""
    entry = part.get("share_load")
    if not entry:
        return True
    label = f"{part['name']} share engine load"
    r = subprocess.run([py, "-I", "-c", SHARE_LOAD, entry], env=local_env(), capture_output=True, text=True)
    try:
        got = json.loads(r.stdout.strip().splitlines()[-1])
    except (IndexError, json.JSONDecodeError):
        rep.row("FAIL", label, f"the load did not finish: {(r.stderr or r.stdout)[-200:]}")
        return False
    if r.returncode or got.get("error"):
        rep.row("FAIL", label, f"{entry}: {got.get('error') or f'exit {r.returncode}'}")
        return False
    rep.row("PASS", label, f"{entry} and its packages import, and the pinned name model loads")
    return True


def torch_free_proof(rep: Report, part: dict, py: Path) -> bool:
    """A part whose torch import is ignored must prove the ignore cannot hide a real need: in its own environment
    torch is NOT installed, its lens still imports, and that lens declares requires_gpu=False (the only path to the
    guarded torch import, conclave_lensrunner api.py _is_lens_runnable). Any other answer is a FAIL. Returns False on
    FAIL so the probe row is not read as clean."""
    if "torch" not in part.get("probe_ignore", {}) or (part["name"] in OLD_TORCH_IGNORE and not part.get("torch_free_entry")):
        return True
    entry = part.get("torch_free_entry")
    label = f"{part['name']} torch-free proof"
    if not entry:
        rep.row("FAIL", label, "torch is ignored by the probe but the part names no torch_free_entry to prove it")
        return False
    r = subprocess.run([py, "-I", "-c", TORCH_FREE, entry], env=local_env(), capture_output=True, text=True)
    try:
        got = json.loads(r.stdout.strip().splitlines()[-1])
    except (IndexError, json.JSONDecodeError):
        rep.row("FAIL", label, f"the proof did not finish: {(r.stderr or r.stdout)[-200:]}")
        return False
    if got.get("error") or got.get("torch_installed") or got.get("requires_gpu") is not False:
        rep.row("FAIL", label, f"{entry}: {got} (torch must be absent, the lens must import, requires_gpu must be False)")
        return False
    rep.row("PASS", label, f"{entry} imports with torch absent and declares requires_gpu=False")
    return True


# import name -> pinned distribution, for the outside names the vendored modules use; a name not here stays probed
IMPORT_DIST = {"PIL": "pillow", "argon2": "argon2-cffi", "cryptography": "cryptography", "en_core_web_sm": "en-core-web-sm",
               "pdfminer": "pdfminer-six", "pikepdf": "pikepdf", "py7zr": "py7zr", "pykeepass": "pykeepass",
               "pymupdf": "pymupdf", "pytesseract": "pytesseract", "spacy": "spacy"}


def installed_by_list(part: dict, mods: list[str]) -> list[str]:
    """Of the outside names the skips would drop, those this part's own lock list installs (or that cannot be told):
    they stay probed, so leaving a module unprobed never loses the check of a package the part really installs."""
    pins = read_list(LOCKS / "lists" / f"{part['name']}_py{part.get('python')}.txt")
    if pins is not None and any(m.get("step") == "spacy_model" for m in part.get("models", [])):
        pins["en-core-web-sm"] = "installed by the part's spacy_model step"
    return [m for m in mods if pins is None or m not in IMPORT_DIST or _norm(IMPORT_DIST[m]) in pins]


def vendored_extras(dirs: list[Path], args: list[str]) -> set[str]:
    """Extras of the vendored obsidian this part installs: on its own pip argument, or asked for by a distribution."""
    got: set[str] = set()
    picked = {Path(a.split("[")[0]).name: set(a.partition("[")[2].rstrip("]").split(",")) for a in args if a != "-e"}
    got |= picked.get(VENDORED, set())
    for d in (d for d in dirs if (d / "pyproject.toml").is_file()):
        proj = tomllib.loads((d / "pyproject.toml").read_text(encoding="utf-8")).get("project", {})
        reqs = list(proj.get("dependencies", []))
        for e in picked.get(d.name, set()):
            reqs += proj.get("optional-dependencies", {}).get(e, [])
        for q in reqs:
            hit = re.match(r"\s*obsidian\s*\[([^\]]*)\]", q, re.I)
            if hit:
                got |= {x.strip().lower() for x in hit.group(1).split(",")}
    return got - {""}


def vendored_reached(dirs: list[Path], start: set[str]) -> dict[str, str]:
    """{vendored module: where it is first reached from}: the part's own non-test code, plus `start` (modules of an
    installed extra), then the vendored modules' own imports. Lazy and relative imports and parent packages count, and so
    does a string that names a vendored module. Raises when it cannot read what it must; the caller then skips nothing."""
    src = next((d / "src" for d in dirs if d.name == VENDORED), None)
    mods = {} if src is None else {_modname(f, src, src): f for f in src.rglob("*.py")}
    if not mods:
        raise ValueError(f"no modules found in {VENDORED}")
    for f in mods.values():  # every vendored module, reached or not: one that cannot be parsed FAILs
        ast.parse(f.read_text(encoding="utf-8"), filename=str(f))

    def refs(f: Path, base: Path):
        me = _modname(f, base, base).split(".")
        pkg = me if f.name == "__init__.py" else me[:-1]
        for n in ast.walk(ast.parse(f.read_text(encoding="utf-8"))):
            names = []
            if isinstance(n, ast.Import):
                names = [a.name for a in n.names]
            elif isinstance(n, ast.ImportFrom):
                top = pkg[: len(pkg) - n.level + 1] if n.level else []
                mod = ".".join(top + ([n.module] if n.module else []))
                names = [mod] + [f"{mod}.{a.name}" for a in n.names]
            elif isinstance(n, ast.Constant) and isinstance(n.value, str) and n.value in mods and "." in n.value:
                names = [n.value]
            for name in names:
                parts = name.split(".")
                for i in range(1, len(parts) + 1):
                    if ".".join(parts[:i]) in mods:
                        yield ".".join(parts[:i]), getattr(n, "lineno", 0)

    todo = [(m, "an installed extra") for m in sorted(start) if m in mods]
    for d in (d for d in dirs if d.name != VENDORED):
        base = d / "src" if (d / "src").is_dir() else d
        for f in d.rglob("*.py"):
            r = f.relative_to(d).parts
            if any(p in ("tests", "test", "docs") or p.startswith(".") for p in r) or f.name.startswith("test_") \
                    or f.name == "conftest.py" or "test_support" in f.name:
                continue
            root = base if f.is_relative_to(base) else d
            todo += [(m, f"{d.name}/{f.relative_to(d).as_posix()}:{ln}") for m, ln in refs(f, root)]
    seen: dict[str, str] = {}
    while todo:
        m, via = todo.pop(0)
        if m not in seen:
            seen[m] = via
            todo += [(n, f"{m}:{ln}") for n, ln in refs(mods[m], src)]
    return seen


def vendored_skips(rep: Report, part: dict, repo: Path, dirs: list[Path]) -> dict[str, str]:
    """The listed pairs of this part that stay unprobed here. The walk only takes pairs away; it never adds one."""
    name = part["name"]
    listed = VENDORED_SKIPS["pairs"].get(name, [])
    if not listed:
        return {}
    if not any(d.name == VENDORED for d in dirs):  # nothing vendored here: nothing is left out of the probe
        rep.row("INFO", f"{name} skip list", f"{VENDORED} is not part of this install, so nothing is left unprobed")
        return {}
    try:
        extras = vendored_extras(dirs, closure(repo, part["roots"]))
        start = {m for e in extras for m in VENDORED_SKIPS["extra_modules"].get(e, [])}
        reached = vendored_reached(dirs, start)
    except Exception as e:  # anything the walk cannot settle: probe everything and say so
        rep.row("FAIL", f"{name} skip check", f"could not check the unprobed list, so everything is probed: "
                f"{type(e).__name__}: {e}"[:300])
        return {}
    out = {}
    for m in listed:
        if any((d / "src" / Path(*m.split("."))).is_dir() for d in dirs if d.name == VENDORED):
            # a skip also covers every name below it, and a pair names one module only
            rep.row("INFO", f"{name} probed", f"{m}: it is now a package, so the listed pair no longer covers it")
        elif m in start:
            rep.row("INFO", f"{name} probed", f"{m}: this part installs its extra")
        elif m in reached:
            rep.row("INFO", f"{name} probed", f"{m}: reached from {reached[m]}")
        else:
            out[m] = "listed (Decision 118) and nothing this part installs imports it"
    return out


def probe(rep: Report, part: dict, repo: Path, py: Path, local: set[str], log: Path) -> None:
    # every in-repo distribution the part installs is probed, not only its roots: code a root pulls in
    # (e.g. the Bridge inside the launcher) runs in this environment too
    dirs = [repo] if part["roots"][0].startswith(".") else [Path(a.split("[")[0]) for a in closure(repo, part["roots"]) if a != "-e"]
    for dist in part.get("no_caller", []):  # SET-9: shipped because it is production code, though nothing calls it yet
        rep.row("INFO", f"{part['name']} {dist}", "installed, no shipped caller yet")
    skip = part.get("probe_skip", [])
    if isinstance(skip, dict):  # {folder prefix: why}; every skipped folder is printed with its reason
        for k, why in sorted(skip.items()):
            rep.row("INFO", f"{part['name']} not probed", f"{k}: {why}")
    not_reached = {**PROBE_CFG.get("not_reached", {}), **part.get("not_reached", {})}
    for mod, why in sorted(not_reached.items()):
        if any((d / "src" / mod.split(".")[0]).is_dir() or (d / mod.split(".")[0]).is_dir() for d in dirs):
            rep.row("INFO", f"{part['name']} not probed", f"{mod}: {why}")
    skipped = {} if part["roots"][0].startswith(".") else vendored_skips(rep, part, repo, dirs)
    for mod, why in sorted(skipped.items()):
        rep.row("INFO", f"{part['name']} not probed", f"{mod}: {why}")
    pkgs, third = scan_imports(dirs, set(local), tuple(skip), (*not_reached, *skipped))
    if skipped:
        dropped = sorted(set(scan_imports(dirs, set(local), tuple(skip), tuple(not_reached))[1]) - set(third))
        kept = installed_by_list(part, dropped)
        if kept:
            third = sorted([*third, *kept])
            dropped = [m for m in dropped if m not in kept]
            rep.row("INFO", f"{part['name']} outside packages still checked", f"its lock list installs: {', '.join(kept)}")
        rep.row("INFO", f"{part['name']} outside packages not checked", ", ".join(dropped) or "none")
    ignore = {**PROBE_CFG.get("ignore", {}), **part.get("probe_ignore", {})}
    glob_ign = PROBE_CFG.get("ignore", {})
    for mod, why in sorted(ignore.items()):
        if mod in third or mod not in glob_ign:  # a project-wide entry is printed only where the part imports it
            rep.row("INFO", f"{part['name']} not probed", f"{mod}: {why}")
    third = [t for t in third if t not in ignore]
    if not torch_free_proof(rep, part, py):
        return
    hold = part.get("hold", {})
    third = [t for t in third if t not in hold]
    for mod, why in sorted(hold.items()):
        rep.row("HOLD", f"{part['name']} {mod}", why)
    r = subprocess.run([py, "-I", "-c", PROBE, ",".join(pkgs), ",".join(third), ",".join(sorted({*not_reached, *skipped}))],
                       env=local_env(), capture_output=True, text=True)
    try:
        bad = json.loads(r.stdout.strip().splitlines()[-1])
    except (IndexError, json.JSONDecodeError):
        rep.row("FAIL", f"{part['name']} load check", f"probe did not finish: {(r.stderr or r.stdout)[-200:]}")
        return
    before = rep.fails
    proven = absent_proofs(rep, part["name"], py, bad)
    if bad:
        for mod, err in sorted(bad.items()):
            rep.row("FAIL", f"{part['name']} import", f"{mod}: {err}")
    elif rep.fails == before:
        rep.row("PASS", f"{part['name']} load check", f"{len(pkgs)} packages and {len(third) - proven} outside modules import")


def absent_proofs(rep: Report, name: str, py: Path, bad: dict[str, str]) -> int:
    """Decision 117 A: for a (part, module) pair on the list whose module is simply not installed, run that pair's
    proof in this environment. Proven: an INFO row, and the module leaves ``bad``. Not proven: a FAIL row, and it
    leaves ``bad`` too (reported once). Anything else stays in ``bad`` and FAILs as before. Returns the number proven."""
    pairs, proven = pap.allowed(name), 0
    for mod in sorted(bad):
        if mod not in pairs or bad[mod] != f"ModuleNotFoundError: No module named '{mod}'":
            continue
        bad.pop(mod)
        ok, what = pap.prove(pairs[mod], py)
        if ok:
            proven += 1
            rep.row("INFO", f"{name}: {mod} not installed, proven not needed ({pairs[mod]['smoke']})", "")
        else:
            rep.row("FAIL", f"{name} import", f"{mod}: not installed, and not proven unneeded: {what}")
    return proven


def replaced_rows(rep: Report, label: str, stdout: str) -> None:
    """A setting workbench_harness.py replaced (its stored file was gone) is shown on screen, old and new path."""
    kept = ""
    for ln in stdout.splitlines():
        if ln.startswith("WORKBENCH-KEPT: "):  # printed before the replace; undo is copying this file back
            kept = ln.split(": ", 1)[1].strip()
        if ln.startswith(("WORKBENCH-HARNESS: REPLACED ", "WORKBENCH-READER-ENVS: REPLACED ")):
            rep.row("WARN", label, ln.split("REPLACED ", 1)[1] + (f"; earlier settings kept at {kept}" if kept else ""))


RUN_BUTTON: dict[str, bool] = {}  # this run's Run-button result per Workbench part (the reader_envs switch needs a PASS)


def harness(rep: Report, part: dict, envs: Path, py: Path, log: Path) -> None:
    """The Workbench's Run launches the harness with its harness.python setting; blank = the Workbench's own Python,
    which does not carry the harness. Point the setting at the harness part's environment and prove it starts."""
    label, hp = f"{part['name']} Run button", env_python(envs / part["harness_from"])
    rep.row("INFO", label, "a blank harness.python on a fresh install would fail at Run, so the installer writes "
                           f"it (the {part['harness_from']} environment) and proves it starts")
    if not hp.exists():
        rep.row("FAIL", label, f"the {part['harness_from']} environment is not built, so harness.python cannot point "
                               "at it; a blank harness.python would fail at Run")
        return
    r = subprocess.run([py, "-I", HERE / "workbench_harness.py", str(hp)], env=local_env(), capture_output=True, text=True)
    out = (r.stdout.strip().splitlines() or [r.stderr.strip()[-200:]])[-1]
    with open(log, "a", encoding="utf-8") as fh:
        fh.write(r.stdout + r.stderr)
    replaced_rows(rep, label, r.stdout)
    if r.returncode == 0 and out.startswith("WORKBENCH-HARNESS: OK"):
        rep.row("PASS", label, out.removeprefix("WORKBENCH-HARNESS: "))
        RUN_BUTTON[part["name"]] = True
    else:
        rep.row("FAIL", label, out.removeprefix("WORKBENCH-HARNESS: "))
        RUN_BUTTON[part["name"]] = False


def hf_hub_cache() -> Path:
    """The cache the readers' from_pretrained reads (huggingface_hub's own default order; no setting is changed)."""
    if os.environ.get("HF_HUB_CACHE"):
        return Path(os.environ["HF_HUB_CACHE"])
    home = Path(os.environ.get("HF_HOME") or Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "huggingface")
    return home / "hub"


def _local_target(m: dict, envs: Path | None = None) -> Path:
    """The folder a reader loads this model from: its env-variable override, else its own default. A default under
    "{models}" is the installer's own models folder (envs/_models), where the reader's setup script put it."""
    ld = m["local_dir"]
    if ld.get("env") and os.environ.get(ld["env"]):
        return Path(os.environ[ld["env"]])
    default = ld["default"]
    if "{models}" in default:
        if envs is None:
            raise ValueError("a {models} folder needs the environments folder")
        return Path(default.replace("{models}", str(envs / "_models")))
    return Path(default).expanduser()


def _lock_conflict(m: dict, target: Path) -> str | None:
    """A reader that keeps its own lock file (HtrQwen, GlmOcr): an existing lock that is not exactly this pin
    means a model someone already put there. Nothing is overwritten then; the reason is returned."""
    if not m.get("reader_lock") or not (target / m["reader_lock"]).is_file():
        return None
    try:
        lock = json.loads((target / m["reader_lock"]).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return f"its lock file cannot be read ({type(exc).__name__})"
    want = {path: meta["sha256"] for path, meta in m["files"].items()}
    if lock.get("revision") != m["revision"] or lock.get("files") != want:
        return f"a model at revision {str(lock.get('revision'))[:12]} is already there with its own lock"
    return None


def _place_local_dir(sc, m: dict, cfg: dict, root: Path, say, envs: Path | None = None) -> bool:
    """A reader that loads from its own folder (its env-variable override, else its default): every file must be
    pinned and match, or nothing is claimed; the reader's own fetch script then downloads and checks as before."""
    target = _local_target(m, envs)
    if _lock_conflict(m, target):  # never overwrite a model that carries a different lock (the model step says so)
        return False
    locs = {"locations": [loc for loc in cfg["locations"] if loc["kind"] != "origin"]}
    for path, meta in sorted(m["files"].items()):
        if not meta.get("sha256") or sc.fetch(meta["sha256"], meta.get("bytes"), f"{m['repo_id']}/{path}", target / path,
                                              locs, root, say=say) is None:
            return False
    return True


def saved_model_wheel(m: dict, envs: Path, log: Path) -> Path | None:
    """A model wheel the installer pip-installs (parts.json "models": spaCy's en_core_web_sm), taken from the saved
    copies first by its pinned sha256 (every saved copy is re-hashed before use). None means not in any saved copy: the original URL is used,
    still pinned by #sha256= (and Obsidian's own content pin is checked after either way)."""
    sc = _saved_copies()
    cfg = sc.load_config()
    locs = [loc for loc in cfg["locations"] if loc["kind"] != "origin"]
    root = INSTALL_ROOT.get("root") or envs.parent
    if not sc.usable(locs, root):
        return None
    fn = m["wheel"].rsplit("/", 1)[-1]
    dest = envs / "_wheelhouse" / fn
    with log.open("a", encoding="utf-8") as fh:
        src = sc.fetch(m["wheel_sha256"], m.get("wheel_bytes"), fn, dest, {"locations": locs}, root,
                       say=lambda msg: _saved_say(msg, fh))
        fh.write(f"saved copy: {fn} <- {src or 'not in any saved copy (original URL, hash-pinned)'}\n")
    return dest if src else None


def model_wheels_before_check(rep: Report, part: dict, envs: Path, py: Path, log: Path) -> bool:
    """Install the part's model wheels (parts.json "models", step spacy_model) BEFORE `pip check`.

    Since Obsidian #67 (PA-3, 11/22) the obsidian dist names en_core_web_sm as a base requirement, so `pip check` in
    every environment holding obsidian (the obsidian part, and the locutus part through add_repos) fails until that
    wheel is in. The model step in models() still runs later and still decides PASS/FAIL against Obsidian's own
    content pin; this only puts the same pinned wheel in first (saved copy first, else the hash-pinned URL)."""
    for m in part.get("models", []):
        if m.get("step") != "spacy_model":
            continue
        try:
            local = saved_model_wheel(m, envs, log)
        except Exception as exc:  # never silent: a FAIL row, then the pinned URL (pip still checks its sha256)
            local = None
            rep.row("FAIL", f"{m['name']} saved copy", f"reading the saved copies failed ({type(exc).__name__}: {exc}); "
                    "trying the original URL, hash-pinned")
        rc = run([py, "-m", "pip", "install", "--no-deps", "--no-index", local], log) if local else \
            run([py, "-m", "pip", "install", "--no-deps", f"{m['wheel']}#sha256={m['wheel_sha256']}"], log)
        if rc:
            rep.row("FAIL", part["name"], f"{m['name']} could not be installed before pip check (see {log})")
            return False
    return True


def saved_models(rep: Report, part: dict, envs: Path) -> None:
    """Decision 30 A: put each pinned Hugging Face snapshot of this reader in place from the saved copies first.
    A snapshot is placed only when every one of its files matches a pin; otherwise the reader's own step below
    downloads it as before. Nothing here marks a model PASS: the model steps below still decide."""
    man = HERE / "models_pinned.json"
    if not man.is_file():
        return
    reader = json.loads(man.read_text(encoding="utf-8")).get("readers", {}).get(part["name"])
    if not reader:
        return
    sc = _saved_copies()
    cfg = sc.load_config()
    root = INSTALL_ROOT.get("root") or envs.parent
    if not sc.usable([loc for loc in cfg["locations"] if loc["kind"] != "origin"], root):
        return
    every = [m for m in reader.get("models", {}).values() if m.get("source") == "huggingface" and m.get("files")]
    hf = [m for m in every if not m.get("local_dir")]
    def say(msg: str) -> None:  # a changed saved copy is a WARN row; plain "not in this copy" stays quiet
        if msg.startswith("WARN"):
            rep.row("WARN", f"{part['name']} saved copy changed", msg[6:].strip())

    placed = [m["repo_id"] for m in hf
              if sc.place_hf_snapshot(m["repo_id"], m["revision"], m["files"], hf_hub_cache(), cfg, root, say=say,
                                      ref=hf_ref(m))]
    for m in every:  # readers that load from their own folder (im2latex): each pinned file straight into that folder
        if m.get("local_dir"):
            placed += [m["repo_id"]] if _place_local_dir(sc, m, cfg, root, say, envs) else []
    rep.row("INFO", f"{part['name']} saved models", f"{len(placed)} of {len(every)} Hugging Face models placed from a saved copy"
            + (f": {', '.join(placed)}" if placed else " (the rest download from the original site, hash-pinned where pinned)"))


def hf_ref(m: dict) -> str:
    """The name the reader's code asks the cache for: a tag ("tag v2.3.0") by its name, else main."""
    ref = str(m.get("revision_ref") or "")
    return ref.split(None, 1)[1] if ref.startswith("tag ") else "main"


def hf_url(repo_id: str, revision: str, path: str) -> str:
    return f"https://huggingface.co/{repo_id}/resolve/{revision}/{path}"


MINERU_MODELS_ENV = "CONCLAVE_MINERU_MODELS_DIR"
MINERU_CONFIG_ENV = "MINERU_TOOLS_CONFIG_JSON"


MINERU_TEMPLATE = "mineru.template-3.2.2.json"  # MinerU's own template at tag mineru-3.2.2-released, kept in the kit
MINERU_TEMPLATE_SHA256 = "1ab17030ab61f15993fa582648056343462a1829eeec48c02be444135428c71e"
DEAD_PROXY = "http://127.0.0.1:9"  # nothing listens there: any web request from MinerU's config step fails loudly


def mineru_template() -> tuple[bytes | None, str]:
    """The kit's pinned MinerU config template, or (None, why). Its bytes must carry the pinned sha256 and be ASCII
    (MinerU opens its config with the system code page). With it seeded, MinerU's models_download never fetches
    the floating @master template from the web (it fetches only when no config exists)."""
    path = HERE / MINERU_TEMPLATE
    try:
        data = path.read_bytes()
    except OSError as exc:
        return None, f"the kit's MinerU template {path} cannot be read ({exc})"
    have = hashlib.sha256(data).hexdigest()
    if have != MINERU_TEMPLATE_SHA256:
        return None, f"the kit's MinerU template {path} has sha256 {have}, not the pinned {MINERU_TEMPLATE_SHA256}"
    if not data.isascii():
        return None, f"the kit's MinerU template {path} is not ASCII"
    return data, ""


def mineru_offline_env(envs: Path) -> dict:
    """The environment MinerU's config step runs in: the install's own config, no models-dir override, the Hugging
    Face cache offline, and every proxy pointed at a port where nothing listens, so a web request fails instead of
    fetching. "offline" in its PASS row is therefore enforced, not assumed."""
    e = dict(os.environ, MINERU_MODEL_SOURCE="huggingface", HF_HUB_OFFLINE="1", **{MINERU_CONFIG_ENV: str(mineru_own_config(envs))})
    for k in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
        e[k] = DEAD_PROXY
    for k in (MINERU_MODELS_ENV, "NO_PROXY", "no_proxy"):
        e.pop(k, None)
    return e


def mineru_own_config(envs: Path) -> Path:
    """Decision 102 A (Jake, 12:27 AM CT 12/27: "hassle free and where it will be known bc its designated there"):
    the install keeps its own MinerU config inside the install folder, and every Ad Astra launcher points MinerU at
    it with MINERU_TOOLS_CONFIG_JSON. A mineru.json in the user's home folder is then never read by Ad Astra, never
    touched, and never stops an install."""
    return Path(os.path.abspath(envs / "_models" / "mineru" / "mineru.json"))


def mineru_cli_bin(envs: Path) -> Path:
    """The folder holding the MinerU program (the side environment envs\\_mineru_cli). The MinerU reader starts
    ``mineru`` by name, so this folder must be on PATH wherever that reader runs. It goes LAST on PATH: it also holds
    that environment's python and pip, which must not shadow any other. A copy of ``mineru`` alone would not do: the
    reader asks the python beside it which engine versions are installed, and refuses to run without that answer."""
    return Path(os.path.abspath(env_bin(envs / "_mineru_cli", "mineru").parent))


def marker_cli_bin(envs: Path) -> Path:
    """The folder holding the Marker program (the side environment envs\\_marker_cli). The MarkerPdf reader starts
    ``marker_single`` by name (shutil.which), so this folder must be on PATH wherever that reader runs. LAST on PATH,
    for the same reason as mineru_cli_bin: it also holds that environment's python and pip."""
    return Path(os.path.abspath(env_bin(envs / "_marker_cli", "marker_single").parent))


def mineru_launcher_lines(envs: Path) -> list[str]:
    """The three lines every launcher carries: the install's own config, CONCLAVE_MINERU_MODELS_DIR cleared for
    that window only (the reader would otherwise prefer it over the config), and the MinerU and Marker programs' folders
    added at the end of PATH for that window. No Windows setting changes."""
    return [f'set "{MINERU_CONFIG_ENV}={mineru_own_config(envs)}"', f'set "{MINERU_MODELS_ENV}="',
            f'set "PATH=%PATH%;{mineru_cli_bin(envs)};{marker_cli_bin(envs)}"']


def add_prereq_paths(root: Path) -> list[str]:
    """Put the tool folders phase 1 recorded (<root>\\.adastra\\prereqs.json) first on PATH for this process and the
    children it starts, so a parts-only or -Only run in a fresh window finds them too (UB Mannheim's Tesseract installer
    never adds itself to PATH). Process only: no permanent PATH or Windows change. Returns the folders added; a missing
    or unreadable record adds none, and each part's own "needs <program>" row then says what is not there."""
    try:
        found = json.loads((root / ".adastra" / "prereqs.json").read_text(encoding="utf-8-sig"))["found"]
        dirs = [found[k] for k in ("tesseract_dir", "poppler_bin", "mutool_dir") if found.get(k)]
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return []
    dirs = [d for d in dirs if isinstance(d, str) and os.path.isdir(d)]
    if dirs:
        rest = [p for p in os.environ.get("PATH", "").split(os.pathsep) if p and p not in dirs]
        os.environ["PATH"] = os.pathsep.join(dirs + rest)
    return dirs


def mineru_pinned_snapshot_name() -> tuple[str, str] | None:
    """(models--<org>--<repo>, revision) of the MinerU model the config must name, from models_pinned.json."""
    try:
        models = json.loads((HERE / "models_pinned.json").read_text(encoding="utf-8"))["readers"]["MinerU"]["models"]
        m = next(v for v in models.values() if v.get("mineru_config"))
        return "models--" + m["repo_id"].replace("/", "--"), m["revision"]
    except (OSError, ValueError, KeyError, StopIteration, AttributeError):
        return None


def _mineru_pipeline_of(cfg: Path) -> Path | None:
    """models-dir.pipeline named by one MinerU config file, or None (missing, unreadable or no entry)."""
    if not cfg.is_file():
        return None
    try:
        pipeline = (json.loads(cfg.read_text(encoding="utf-8")).get("models-dir") or {}).get("pipeline")
    except (OSError, ValueError, AttributeError):
        pipeline = None
    return Path(pipeline) if isinstance(pipeline, str) and pipeline else None


def _same_dir(a: Path, b: Path) -> bool:
    return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))


def _home_mineru_note() -> str:
    home = Path.home() / "mineru.json"
    return f"; {home} exists and is left untouched (Ad Astra launchers do not read it)" if home.exists() else ""


def _aside_name(cfg: Path) -> Path:
    """A .kept-<stamp>[-n] name that does not exist yet, so a set-aside never replaces an earlier one (POSIX rename
    would)."""
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    for n in range(1000):
        kept = cfg.with_name(f"{cfg.name}.kept-{stamp}" + (f"-{n}" if n else ""))
        if not os.path.lexists(kept):
            return kept
    raise OSError(f"no free set-aside name next to {cfg}")


def _mineru_config(snapshot: Path, envs: Path, log: Path) -> tuple[str, str]:
    """The MinerU reader finds its models only through its config, so a placed snapshot is not enough (reviewer 3,
    #86). Decision 102 A: the config is the install's own file (mineru_own_config), never the home folder's. If that
    file already names the pinned snapshot it is kept. Otherwise the kit's sha-pinned MinerU 3.2.2 template is checked
    first (nothing is moved if it is wrong), the earlier file is renamed aside (.kept-<stamp>, never deleted or written
    over, SEC-8), the template is written with an exclusive create, and MinerU's own models_download fills in
    models-dir.pipeline, run fully offline (mineru_offline_env): it finds the config there, so it never fetches its
    @master template, and the Hugging Face cache can only resolve the pinned snapshot just placed. The file is read
    back and must name that snapshot. Returns (PASS | FAIL, reason)."""
    cfg = mineru_own_config(envs)
    note = _home_mineru_note()
    pdir = _mineru_pipeline_of(cfg)
    if pdir is not None and _same_dir(pdir, snapshot):
        return "PASS", f"the install's own MinerU config {cfg} names the pinned snapshot (kept as it was){note}"
    tpl, why = mineru_template()
    if tpl is None:
        return "FAIL", f"{why}; nothing was changed and the MinerU reader would not find its models"
    aside = ""
    try:
        if os.path.lexists(cfg):
            kept = _aside_name(cfg)
            cfg.rename(kept)
            aside = f"; the earlier {cfg.name} (naming {pdir}) was kept as {kept.name}"
        cfg.parent.mkdir(parents=True, exist_ok=True)
        with open(cfg, "xb") as fh:  # exclusive create: never over a file; bytes, so no line-ending change
            fh.write(tpl)
    except OSError as exc:
        return "FAIL", f"could not set up the install's own MinerU config {cfg} ({exc}){aside}; the MinerU reader would not find its models"
    cli = env_python(envs / "_mineru_cli")
    rc = run([cli, "-m", "mineru.cli.models_download", "-s", "huggingface", "-m", "pipeline"], log, env=mineru_offline_env(envs))
    pdir = _mineru_pipeline_of(cfg)
    if rc == 0 and pdir is not None and _same_dir(pdir, snapshot):
        return "PASS", (f"MinerU wrote the install's own config {cfg} offline (from the kit's pinned 3.2.2 template, no web "
                        f"access) and it names the pinned snapshot{aside}{note}")
    return "FAIL", (f"the install's own MinerU config {cfg} was not written with the pinned snapshot "
                    f"(models_download exit {rc}; models-dir.pipeline = {pdir}); the MinerU reader would not find it (see {log}){aside}")


PLACEABLE = ("huggingface", "github_release", "datalab_cdn", "modelscope")  # modelscope: Decision 167 (RapidOcr/), every file sha256-pinned from its published listing


def _settings_dir(envs: Path, sd: dict, log: Path) -> Path | None:
    """The model folder as the reader's own library computes it, read in that library's environment. The library reads its own
    override variable from the plain environment (surya: MODEL_CACHE_DIR, marker: FONT_DIR): the manifest names it in
    ``env_names`` and ONLY those names reach this child, so the installer places and checks the folder the reader will use
    (the allow-list would otherwise drop it and the model row would be a false OK: R3j on #199)."""
    try:
        r = subprocess.run([str(env_python(envs / sd["env"])), "-I", "-c", sd["code"]], env=local_env(also_names=sd.get("env_names", ())), capture_output=True, text=True,
                           check=False)
    except OSError as exc:  # the environment is not built: a named FAIL upstream
        with log.open("a", encoding="utf-8") as fh:
            fh.write(f"could not start {sd['env']}: {exc}\n")
        return None
    with log.open("a", encoding="utf-8") as fh:
        fh.write(r.stdout + r.stderr)
    out = r.stdout.strip().splitlines()
    return Path(out[-1]) if r.returncode == 0 and out else None


def _package_dir(py: Path, pd: dict, log: Path) -> Path | None:
    """A folder inside an installed package of the reader's environment, found without importing the package."""
    code = "import importlib.util,sys;s=importlib.util.find_spec(sys.argv[1]);print(s.submodule_search_locations[0])"
    r = subprocess.run([str(py), "-I", "-c", code, pd["package"]], env=local_env(), capture_output=True, text=True, check=False)
    with log.open("a", encoding="utf-8") as fh:
        fh.write(r.stdout + r.stderr)
    if r.returncode != 0 or not r.stdout.strip():
        return None
    return Path(r.stdout.strip().splitlines()[-1]) / pd["sub"]


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def _bundled_check(rep: Report, label: str, m: dict, py: Path, log: Path) -> None:
    """Model files shipped inside a locked wheel (rapidocr's own models): nothing is fetched or written; each file
    the reader will load is hash-checked where the installed package keeps it."""
    pd = m["package_dir"]
    what = f"{pd['package']} built-in models"
    set_vars = [v for v in m.get("requires_unset_env", []) if os.environ.get(v, "").strip()]
    if set_vars:  # the reader would load its models from that folder instead of the ones checked here
        rep.row("FAIL", label, f"{what}: {', '.join(set_vars)} is set, so the reader would not use the checked models "
                "(clear it, or pin what that folder holds)")
        return
    target = _package_dir(py, pd, log)
    if target is None:
        rep.row("FAIL", label, f"{what}: package {pd['package']} not found in the environment (see {log})")
        return
    bad = []
    for name, meta in sorted((m.get("files") or {}).items()):
        f = target / name
        if not f.is_file() or f.stat().st_size != meta.get("bytes") or _sha256(f) != meta.get("sha256"):
            bad.append(name)
    if bad or not m.get("files"):
        rep.row("FAIL", label, f"{what}: {len(bad)} of {len(m.get('files') or {})} files missing or not the pinned bytes at "
                f"{target} (first: {bad[0] if bad else 'none pinned'})")
        return
    rep.row("PASS", label, f"{what}: {len(m['files'])} files hash-checked in place at {target} (shipped in the locked wheel)")


def pinned_models(rep: Report, part: dict, spoke: Path, envs: Path, py: Path, log: Path) -> None:
    """HR 13/14: every Hugging Face model of this reader in models_pinned.json, at its pinned revision, each file
    hash-checked. Saved copies first, then the original site at the pinned commit; a file whose bytes do not
    match is never used. A reader with its own lock file gets that lock written in its own format, then its own
    fetch script re-checks every file (offline: it only verifies a matching lock)."""
    label = f"{part['name']} model"
    reader = json.loads((HERE / "models_pinned.json").read_text(encoding="utf-8")).get("readers", {}).get(part["name"])
    every = [m for m in (reader or {}).get("models", {}).values() if m.get("source") != "reference"]
    for m in every:  # a model this step cannot fetch yet (modelscope, a CDN not measured) is a FAIL, never skipped
        if m.get("unused_reason"):  # pinned and saved, but traced as not loaded by the installed reader
            rep.row("INFO", label, f"{', '.join(sorted(m.get('files') or {})[:2])}...: kept pinned and saved, not placed: {m['unused_reason']}")
            continue
        if m.get("source") == "package_bundled":  # shipped inside a locked wheel: checked in place below
            continue
        if m.get("source") not in PLACEABLE or m.get("not_placed_reason") or m.get("unmeasured_reason"):
            rep.row("FAIL", label, f"{', '.join(sorted(m.get('files') or {})[:2]) or m.get('source')}...: from "
                    f"{m.get('source')}, {m.get('not_placed_reason') or m.get('unmeasured_reason') or 'not measured yet'}; not installed")
    hf = [m for m in every if m.get("source") in PLACEABLE and not m.get("not_placed_reason")
          and not m.get("unmeasured_reason") and not m.get("unused_reason")]
    if not every:
        rep.row("FAIL", label, f"no model pinned for {part['name']} in models_pinned.json")
        return
    for m in every:
        if m.get("source") == "package_bundled" and not m.get("unused_reason"):
            _bundled_check(rep, label, m, py, log)
    sc = _saved_copies()
    cfg = sc.load_config()  # every location, the original site last
    root = INSTALL_ROOT.get("root") or envs.parent
    for m in hf:
        what = f"{m['repo_id']}@{m['revision'][:7]}" if m.get("repo_id") else f"{m.get('source')} ({', '.join(sorted(m.get('files') or {})[:2])}{', ...' if len(m.get('files') or {}) > 2 else ''})"
        files = m.get("files") or {}
        unpinned = [p for p, meta in files.items() if not meta.get("sha256")]
        if not files or unpinned:
            rep.row("FAIL", label, f"{what}: {len(unpinned) or 'no'} file(s) without a pinned sha256; not installed")
            continue
        if m.get("local_dir"):
            target = _local_target(m, envs)
            clash = _lock_conflict(m, target)
            if clash:
                rep.row("HOLD", label, f"{what}: {clash} at {target}; left untouched (move it aside to install the pinned one)")
                continue
        elif m.get("settings_dir"):  # a folder the reader's own library names (surya's MODEL_CACHE_DIR)
            target = _settings_dir(envs, m["settings_dir"], log)
            if target is None:
                rep.row("FAIL", label, f"{what}: could not read the model folder from {m['settings_dir']['env']} (see {log})")
                continue
        elif m.get("package_dir"):  # inside the reader's own environment (pix2tex reads model/checkpoints there)
            target = _package_dir(py, m["package_dir"], log)
            if target is None:
                rep.row("FAIL", label, f"{what}: package {m['package_dir']['package']} not found in the environment (see {log})")
                continue
        else:
            repo_dir = hf_hub_cache() / ("models--" + m["repo_id"].replace("/", "--"))
            target = repo_dir / "snapshots" / m["revision"]
        came: dict[str, int] = {}
        bad = []
        with log.open("a", encoding="utf-8") as fh:
            for path, meta in sorted(files.items()):
                src = sc.fetch(meta["sha256"], meta.get("bytes"), f"{m.get('repo_id', part['name'])}/{path}", target / path,
                               cfg, root, origin_url=meta.get("url") or hf_url(m["repo_id"], m["revision"], path),
                               say=lambda msg: _saved_say(msg, fh))
                if src is None:
                    bad.append(path)
                else:
                    came[src] = came.get(src, 0) + 1
        if bad:
            rep.row("FAIL", label, f"{what}: {len(bad)} of {len(files)} files not found with the pinned sha256 "
                    f"(first: {bad[0]}; see {log})")
            continue
        if not (m.get("local_dir") or m.get("package_dir") or m.get("settings_dir")):  # the standard cache: the ref the reader asks for
            (repo_dir / "refs").mkdir(parents=True, exist_ok=True)  # (main, or a tag such as v2.3.0) names the pin
            (repo_dir / "refs" / hf_ref(m)).write_text(m["revision"], encoding="utf-8")
        where = ", ".join(f"{n} from {k}" for k, n in sorted(came.items()))
        if any("on Jake's PC" in str(meta.get("sha256_source", "")) and "file listing" not in str(meta.get("sha256_source", ""))
               for meta in files.values()):  # a site that publishes its own hashes (ModelScope's listing) is not trust-on-first-use
            where += "; hashes measured on the PC, the site publishes none (trust on first use)"
        if m.get("reader_lock"):
            lock = target / m["reader_lock"]
            if not lock.is_file():
                lock.write_text(json.dumps({"repo": m["repo_id"], "revision": m["revision"],
                                            "files": {p: meta["sha256"] for p, meta in sorted(files.items())}}, indent=2),
                                encoding="utf-8")
            script = spoke / m.get("reader_check", "scripts/fetch_model.py")
            rc = run([py, script], log, cwd=spoke)
            last = (log.read_text(encoding="utf-8", errors="replace").strip().splitlines() or [""])[-1].strip()
            if rc != 0 or last != "PASS":
                rep.row("FAIL", label, f"{what}: files match the pin, but the reader's own check did not pass (see {log})")
                continue
            rep.row("PASS", label, f"{what}: {len(files)} files hash-checked ({where}); the reader's own lock check passed")
        else:
            if m.get("mineru_config"):
                cfg_state, cfg_why = _mineru_config(target, envs, log)
                if cfg_state != "PASS":
                    rep.row(cfg_state, label, f"{what}: files match the pin, but {cfg_why}")
                    continue
                where += f"; {cfg_why}"
            note = "" if m.get("local_dir") or m.get("package_dir") or m.get("settings_dir") or m.get("pinned_in_code") else \
                "; the reader's code does not name this revision yet (Conclave follow-up), so this pin holds offline"
            rep.row("PASS", label, f"{what}: {len(files)} files hash-checked ({where}) at {target}{note}")


def spoke_pinned_folders(rep: Report, part: dict) -> None:
    """A reader that places its own pinned models (OcrPaddle: its side-environment warmup fetches, hash-checks and
    unpacks each archive; Conclave #3194). Checked here, independently, against models_pinned.json: every archive
    entry names its folder under the reader's local_root and the sha256 + bytes of each file kept from it. Read
    only: a missing or different file is a FAIL row and is never moved, replaced or deleted."""
    label = f"{part['name']} model"
    reader = json.loads((HERE / "models_pinned.json").read_text(encoding="utf-8")).get("readers", {}).get(part["name"]) or {}
    root = reader.get("local_root")
    entries = [(fn, meta) for m in reader.get("models", {}).values() for fn, meta in (m.get("files") or {}).items()]
    if not root or not entries or not all(meta.get("folder") and meta.get("kept_files") for _, meta in entries):
        rep.row("FAIL", label, f"models_pinned.json has no local_root, folder and kept_files for every {part['name']} archive")
        return
    base = Path(root).expanduser()
    problems, n = [], 0
    for fn, meta in entries:
        folder = base / meta["folder"]
        for name, pin in meta["kept_files"].items():
            n += 1
            f = folder / name
            if not f.is_file():
                problems.append(f"{f} is missing")
            elif f.stat().st_size != pin["bytes"] or _sha256(f) != pin["sha256"]:
                problems.append(f"{f} does not match its pin ({fn})")
    if problems:
        rep.row("FAIL", label, f"{len(problems)} of {n} pinned files not in place (the side-environment warmup places them): "
                + "; ".join(problems[:4]) + (" ..." if len(problems) > 4 else ""))
    else:
        rep.row("PASS", label, f"{len(entries)} pinned model folders under {base}, all {n} files match models_pinned.json")


def spacy_pin_ok(py: Path, name: str, log: Path) -> bool:
    """The installed spaCy model matches the pin in Obsidian's own code."""
    chk = ("import sys, en_core_web_sm; from pathlib import Path; from obsidian.detect import PINNED_MODELS, model_sha256;"
           "d = Path(en_core_web_sm.__file__).parent / sys.argv[1];"
           "sys.exit(0 if model_sha256(d) == PINNED_MODELS[sys.argv[1]] else 3)")
    return run([py, "-I", "-c", chk, name], log) == 0


def models(rep: Report, part: dict, src: Path, repo: Path, envs: Path, py: Path, log: Path) -> None:
    saved_models(rep, part, envs)
    mdir = envs / "_models"
    for m in part.get("models", []):
        label = f"{part['name']} model"
        step = m["step"]
        spoke = repo / part["roots"][0].split("[")[0]
        if step == "unpinned":
            rep.row("FAIL", label, f"{m['what']}: no pinned revision and hash in the project yet, so it is not installed")
        elif step == "pinned_models":
            pinned_models(rep, part, spoke, envs, py, log)
        elif step == "spoke_pinned_folders":
            spoke_pinned_folders(rep, part)
        elif step == "htrlens_models":
            rc = run([py, "-I", HERE / "htrlens_models.py"], log)
            rep.row("PASS" if rc == 0 else "FAIL", label, "Kraken + TrOCR fetched, hash-checked, load offline" if rc == 0 else f"see {log}")
        elif step == "spoke_script":
            args = [a.replace("{models}", str(mdir)) for a in m.get("args", [])]
            rc = run([py, HERE / "hf_spoke_run.py", m["script"], *args], log, cwd=spoke)
            exp = m.get("expect_abs", "").replace("{models}", str(mdir)) or (str(spoke / m["expect"]) if m.get("expect") else "")
            ok = rc == 0 and (not exp or Path(exp).is_file())
            if not ok:
                rep.row("FAIL", label, f"{m['script']} failed (see {log})")
            elif m.get("unpinned"):
                rep.row("FAIL", label, f"{m['script']} fetched it, but {m['unpinned']}; not trusted until pinned")
            else:
                rep.row("PASS", label, f"{m['script']} done (the script pins revision and hash)")
        elif step == "docling_download":
            rc = run([py, "-c", "import sys;from pathlib import Path;from docling.utils.model_downloader import download_models;"
                      "download_models(output_dir=Path(sys.argv[1]))", mdir / "docling_artifacts"], log)
            rep.row("FAIL", label, "Docling models fetched, but with no pinned revision or hash; not trusted until pinned"
                    if rc == 0 else f"Docling model download failed (see {log})")
        elif step == "mineru_download":
            cli = env_python(envs / "_mineru_cli")
            e = dict(os.environ, MINERU_MODEL_SOURCE="huggingface", **{MINERU_CONFIG_ENV: str(mineru_own_config(envs))})
            e.pop(MINERU_MODELS_ENV, None)  # Decision 102 A: never the home folder's mineru.json, even on this old path
            rc = run([cli, "-m", "mineru.cli.models_download", "-s", "huggingface", "-m", "pipeline"], log, env=e)
            rep.row("FAIL", label, "PDF-Extract-Kit fetched, but with no pinned revision or hash; not trusted until pinned"
                    if rc == 0 else f"PDF-Extract-Kit download failed (see {log})")
        elif step == "spacy_model":
            try:  # Decision 30 A / HR 14: the saved copy first, so no internet is needed
                local = saved_model_wheel(m, envs, log)
            except Exception as exc:  # never silent: a FAIL row. Then the pinned URL on purpose: pip still checks its
                local = None          # sha256 and Obsidian's content pin decides below, so nothing unchecked goes in
                rep.row("FAIL", f"{m['name']} saved copy", f"reading the saved copies failed ({type(exc).__name__}: {exc}); "
                        "trying the original URL, hash-pinned")
            rc = run([py, "-m", "pip", "install", "--no-deps", "--no-index", local], log) if local else \
                run([py, "-m", "pip", "install", "--no-deps", f"{m['wheel']}#sha256={m['wheel_sha256']}"], log)
            ok = rc == 0 and spacy_pin_ok(py, m["name"], log)
            rep.row("PASS" if ok else "FAIL", label, f"{m['name']} matches Obsidian's own pin" if ok else f"{m['name']} missing or does not match the pin (see {log})")
        else:
            rep.row("FAIL", label, f"unknown model step {step!r}")


READER_ENVS_SCHEMA = 1
_MEASURE = (
    "import json,sys,importlib.metadata as m\n"
    "eps=sorted({e.name for e in m.entry_points(group='conclave.lenses')})\n"
    "try:\n    cv=m.version('conclave-contracts')\nexcept m.PackageNotFoundError:\n    cv=None\n"
    "print(json.dumps({'python_version':sys.version.split()[0],'executable':sys.executable,'lens_ids':eps,'contracts_version':cv}))\n"
)


def dir_bytes(path: Path) -> int:
    total = 0
    for root, _dirs, files in os.walk(path):
        for f in files:
            try:
                total += (Path(root) / f).lstat().st_size
            except OSError:
                pass
    return total


def reader_entry(rep: Report, part: dict, envs: Path, outcome: str) -> dict:
    """Measure, with the reader's own Python in isolated mode, what LensRunner's launcher needs to start it there
    (design: installer/DESIGN_reader_env_launcher_2026-11-22.md section 2). Nothing is copied from parts.json."""
    name = part["name"]
    env = envs / name
    py = env_python(env)
    lst = f"{name}_py{part['python']}.txt"
    lp = LOCKS / "lists" / lst
    entry = {"part": name, "env": str(env), "python": str(py), "list": lst,
             "list_sha256": hashlib.sha256(lp.read_bytes()).hexdigest() if lp.is_file() else None,
             "built_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "status": outcome,
             "host_selftest": "NOT_RUN: not yet hand-shaken"}
    if not py.exists():
        rep.row("FAIL", f"{name} reader record", f"its Python is missing: {py}")
        entry["status"] = "FAIL"
        return entry
    got = subprocess.run([str(py), "-I", "-c", _MEASURE], env=local_env(), capture_output=True, text=True)
    try:
        facts = json.loads(got.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        rep.row("FAIL", f"{name} reader record", f"its Python did not answer (exit {got.returncode}): {got.stderr.strip()[-300:]}")
        entry["status"] = "FAIL"
        return entry
    entry.update({k: facts[k] for k in ("python_version", "lens_ids", "contracts_version")})
    entry["size_bytes"] = dir_bytes(env)
    probs = []
    if not facts["lens_ids"]:
        probs.append("no reader is registered under conclave.lenses in its own environment")
    if not facts["contracts_version"]:
        probs.append("conclave-contracts is not installed in its own environment")
    if not facts["python_version"].startswith(part["python"] + "."):
        probs.append(f"runs Python {facts['python_version']}, the build declares {part['python']}")
    if os.path.normcase(os.path.realpath(facts["executable"])) != os.path.normcase(os.path.realpath(py)):
        probs.append(f"answered from {facts['executable']}, not {py}")
    for pr in probs:
        rep.row("FAIL", f"{name} reader record", pr)
    if probs:
        entry["status"] = "FAIL"
    else:
        rep.row("INFO", f"{name} reader record", f"{', '.join(facts['lens_ids'])} on Python {facts['python_version']}, "
                f"{entry['size_bytes'] / 1e6:,.0f} MB on disk; recorded as {entry['status']}")
    return entry


_FIND_HOST = "import os,conclave_lensrunner as m;print(os.path.join(os.path.dirname(m.__file__),'reader_host.py'))"


def host_selftest(rep: Report, entries: list[dict], envs: Path, run_env: str = "harness_adapters") -> None:
    """Hand-shake each reader environment with LensRunner's reader host, run by that reader's own Python in isolated
    mode (Conclave #2913, LensRunner 0.1.0a2; command and answer: reader-envs/HANDOFF_reader_host_2026-11-22.md).
    The host file comes from the Run environment, the one the Workbench starts. A host that answers anything but ok
    turns the entry to FAIL. A LensRunner without a reader host yet leaves NOT_RUN, said as such, never a pass."""
    rpy = env_python(envs / run_env)
    got = subprocess.run([str(rpy), "-I", "-c", _FIND_HOST], env=local_env(), capture_output=True, text=True) if rpy.exists() else None
    host = Path(got.stdout.strip()) if got is not None and got.returncode == 0 else None
    if host is None or not host.is_file():
        why = f"the Run environment ({run_env}) is not installed" if got is None else \
            "the Run environment's LensRunner has no reader host (needs LensRunner 0.1.0a2, Conclave #2913)"
        for e in entries:
            e["host_selftest"] = f"NOT_RUN: {why}"
        rep.row("INFO", "reader host self-test", f"not run: {why}; LensRunner still hand-shakes every reader live at each run")
        return
    run_vars = local_env()
    # the launchers add the MinerU and Marker programs at the end of PATH (mineru_launcher_lines); the pre-run check
    # sees the same
    run_vars["PATH"] = os.pathsep.join(p for p in (run_vars.get("PATH", ""), str(mineru_cli_bin(envs)),
                                                   str(marker_cli_bin(envs))) if p)
    for e in entries:
        if e["status"] == "FAIL" or not e.get("lens_ids"):
            continue
        cmd = [e["python"], "-I", str(host), "--self-test"] + [x for i in e["lens_ids"] for x in ("--lens-id", i)]
        r = subprocess.run(cmd, env=run_vars, capture_output=True, text=True)
        try:
            ans = json.loads(r.stdout.strip().splitlines()[-1])
        except (ValueError, IndexError):
            ans = None
        if not isinstance(ans, dict):
            e["host_selftest"] = {"ok": False, "exit": r.returncode, "stderr_tail": r.stderr.strip()[-300:]}
            rep.row("FAIL", f"{e['part']} reader host", f"no answer (exit {r.returncode}): {r.stderr.strip()[-300:]}")
            e["status"] = "FAIL"
            continue
        e["host_selftest"] = ans
        missing = sorted(set(e["lens_ids"]) - set(ans.get("lens_ids") or []))
        if r.returncode == 0 and ans.get("ok") is True and not missing:
            rep.row("PASS", f"{e['part']} reader host", f"{', '.join(e['lens_ids'])} import and pass the pre-run check in their own environment")
        else:
            bits = [f"{k}: {ans[k]}" for k in ("import_failures", "prerun_problems", "prerun_error") if ans.get(k)]
            if missing:
                bits.append(f"did not answer for {', '.join(missing)}")
            rep.row("FAIL", f"{e['part']} reader host", "; ".join(bits) or f"answered not ok (exit {r.returncode})")
            e["status"] = "FAIL"


def write_reader_envs(envs: Path, entries: list[dict]) -> Path:
    """envs/reader_envs.json: one entry per reader environment. A partial run (--only) replaces only the parts it
    rebuilt. Written whole to a temp file, then renamed, so a reader never sees half a file."""
    out = envs / "reader_envs.json"
    keep: dict[str, dict] = {}
    if out.is_file():
        try:
            keep = {e["part"]: e for e in json.loads(out.read_text(encoding="utf-8")).get("readers", [])}
        except (ValueError, KeyError, AttributeError):
            keep = {}  # unreadable: rebuilt from this run only; the parts not rebuilt are absent, so they read as not installed
    for e in entries:
        keep[e["part"]] = e
    lsum = LOCKS / "SOURCE_SHA256.txt"
    doc = {"schema": READER_ENVS_SCHEMA, "provisional": False,  # LensRunner 0.1.0a2 (Conclave #2913) refuses a provisional record
           "locks_sha256": hashlib.sha256(lsum.read_bytes()).hexdigest() if lsum.is_file() else None,
           "readers": [keep[k] for k in sorted(keep)]}
    tmp = out.with_suffix(".tmp")
    tmp.write_text(json.dumps(doc, indent=1) + "\n", encoding="utf-8")
    os.replace(tmp, out)
    return out


def turn_on_reader_envs(rep: Report, record: Path, envs: Path, parts: list[dict], dry: bool) -> None:
    """Go-live: point the Workbench's harness.reader_envs setting at the record, so each reader runs from its own
    environment (otherwise the installed app runs only what the harness environment carries: the Fast preset).
    Gate (coordinator ruling 11/23, logged for Jake's audit): at least one reader PASS in the record and this run's
    Workbench Run-button row PASS; the preset probe then proves the setting before it stays on, and LensRunner
    itself refuses any reader that is not PASS in the record. Every reader is listed by name as usable or not, so a
    partial install never reads as a full one. Undo: clear "Reader environments record" in Settings > Harness."""
    label = "workbench reader environments"
    wb = next((p for p in parts if p.get("harness_from")), None) or next(
        (p for p in json.loads((HERE / "parts.json").read_text(encoding="utf-8"))["parts"] if p.get("harness_from")), None)
    if dry or wb is None:
        return
    hpy = env_python(envs / wb["harness_from"])
    try:
        entries = json.loads(record.read_text(encoding="utf-8"))["readers"]
        passed = sorted(e["part"] for e in entries if e.get("status") == "PASS")
        notok = sorted(f"{e['part']} ({e.get('status', 'no status')})" for e in entries if e.get("status") != "PASS")
    except (OSError, ValueError, KeyError, TypeError) as exc:
        rep.row("FAIL", label, f"harness.reader_envs left off: the record {record} could not be read back ({exc})")
        return
    rep.row("INFO", "readers usable", f"{len(passed)}: {', '.join(passed) or 'none'}")
    if notok:
        rep.row("WARN", "readers NOT usable", f"{len(notok)} (LensRunner refuses each; see its rows above): {', '.join(notok)}")
    rb = RUN_BUTTON.get(wb["name"])
    why = ("no reader environment passed" if not passed else
           f"the {wb['name']} Run button was not checked in this run" if rb is None else
           f"the {wb['name']} Run button row failed" if not rb else
           f"the {wb['harness_from']} environment is not built" if not hpy.exists() else "")
    if why:
        rep.row("WARN", label, f"harness.reader_envs LEFT OFF ({why}); the installed app runs only what the "
                               f"{wb['harness_from']} environment carries")
        return
    wpy = env_python(envs / wb["name"])
    r = subprocess.run([wpy, "-I", HERE / "workbench_harness.py", "--reader-envs", str(record), str(hpy)],
                       env=local_env(), capture_output=True, text=True)
    out = (r.stdout.strip().splitlines() or [r.stderr.strip()[-200:]])[-1]
    replaced_rows(rep, label, r.stdout)
    if r.returncode == 0 and out.startswith("WORKBENCH-READER-ENVS: OK"):
        part_note = f" ({len(notok)} not usable, listed above)" if notok else ""
        rep.row("PASS", label, f"harness.reader_envs on: {len(passed)} readers usable{part_note}; "
                + out.removeprefix("WORKBENCH-READER-ENVS: OK "))
    else:
        rep.row("FAIL", label, out.removeprefix("WORKBENCH-READER-ENVS: "))


def learning_folders(rep: Report, cfg: dict, root: Path, dry: bool) -> None:
    """<root>/learning/<aim>/ with inbox, approved, held-aside, feedback, an empty manifest.jsonl and a README.md.
    Create-only: anything already there is left exactly as it is (SEC-8), so upgrade and repair are safe."""
    lf = cfg.get("learning")
    if not lf:
        rep.row("FAIL", "learning folders", "parts.json declares no learning folders (SET-9)")
        return
    base = root / "learning"
    if dry:
        rep.row("TODO", "learning folders", f"{base}: {', '.join(lf['aims'])}")
        return
    made = 0
    try:
        for aim in lf["aims"]:
            d = base / aim
            for sub in lf["subdirs"]:
                if not (d / sub).is_dir():
                    (d / sub).mkdir(parents=True)
                    made += 1
            man = d / "manifest.jsonl"
            if not man.exists():
                man.write_text("", encoding="utf-8")
                made += 1
            readme = d / "README.md"
            if not readme.exists():
                readme.write_text(
                    f"# Learning folder: {aim}\n\nCreated by the installer. Layout and rules: learning-folders design "
                    "section 2.\n\n- inbox/: waiting for approval; the connector never reads here\n"
                    "- approved/: the only place the connector reads\n- held-aside/: items taken out, never deleted, "
                    "with the reason\n- feedback/: reports the connector wrote, one per run\n"
                    "- manifest.jsonl: one line per item (sha256, class, source, added_at, added_by, gate result)\n\n"
                    "Class P (derived from a real report) is never put in a package backup.\n", encoding="utf-8")
                made += 1
    except OSError as e:
        rep.row("FAIL", "learning folders", f"could not create under {base}: {e}")
        return
    rep.row("PASS", "learning folders", f"{len(lf['aims'])} aims under {base}; {made} new item(s), existing contents untouched")


LOCUTUS_KEY_ENV = "CONCLAVE_LOCUTUS_KEY_FILE"  # read by conclave_locutus_rulings.wiring (Conclave)
LAUNCHER_MARK = "REM adastra-launcher v1 (written by the Nestegg installer; safe to delete, the next install writes it again)"
REVIEW_SURFACES = (("Open Workbench.cmd", "workbench", "conclave-workbench"),)


def locutus_key_path() -> Path:
    """The capture key's home: the user profile itself (never redirected to OneDrive, unlike Documents or Desktop),
    outside the install folder (so no saved copy, backup bundle or repo under it ever holds it)."""
    return Path.home() / ".adastra_keys" / "locutus" / "partition_key_v1"


def _key_place_problem(key: Path, install_root: Path) -> str | None:
    """Why this folder must not hold the key, or None. Checked before the folder is made and again after.
    The path is always resolved (non-strict resolve follows every junction or symlink in the part that exists),
    so a link above a folder that does not exist yet (the first install) cannot point the key into OneDrive,
    the install folder or a repo. Both the raw and the resolved path are checked."""
    folders = [key.parent.resolve(), key.parent.absolute()]
    for folder in folders:
        for var in ("OneDrive", "OneDriveConsumer", "OneDriveCommercial"):
            od = os.environ.get(var, "").strip()
            if not od:
                continue
            for odp in {Path(od).absolute(), Path(od).resolve()}:
                if folder == odp or odp in folder.parents:
                    return f"{folder} is inside OneDrive ({var})"
        if "onedrive" in str(folder).lower():
            return f"{folder} looks like a OneDrive folder"
    folder = folders[0]
    root = install_root.resolve()
    if folder == root or root in folder.parents:
        return f"{folder} is inside the install folder {root}"
    for d in (folder, *folder.parents):
        if (d / ".git").exists():
            return f"{folder} is inside a git repository ({d})"
    return None


def make_locutus_key(key: Path) -> bool:
    """Write a new random key (64 hex characters from the OS random source) only if no file is there. The create is
    exclusive (O_EXCL), so an existing key can never be overwritten, even by a race. The key is never printed or
    logged. Returns False when a key already exists. The 0o600 mode applies on Linux/macOS only; Windows ignores it,
    so there the file carries the ACL of the user profile folder (the user, SYSTEM and Administrators by default)."""
    import secrets
    key.parent.mkdir(parents=True, exist_ok=True)
    try:
        fd = os.open(key, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        return False
    with os.fdopen(fd, "w", encoding="ascii") as fh:
        fh.write(secrets.token_hex(32))
    return True


def _write_launcher(path: Path, key: Path, exe: Path, envs: Path) -> str | None:
    """A double-click launcher that starts one review surface with capture switched on (the variable is set for
    that window only; no Windows setting changes). A file there that this installer did not write is never
    replaced. Returns why it was not written, or None."""
    if path.exists() and LAUNCHER_MARK not in path.read_text(encoding="utf-8", errors="replace"):
        return f"{path.name} already exists and was not written by this installer; left untouched"
    lines = ["@echo off", LAUNCHER_MARK, f'set "{LOCUTUS_KEY_ENV}={key}"', *mineru_launcher_lines(envs), f'start "" "{exe}"']
    path.write_text("\r\n".join(lines) + "\r\n", encoding="utf-8", newline="")
    return None


def locutus_capture(rep: Report, envs: Path, install_root: Path, dry: bool) -> None:
    """Decision 57 A (Jake, 11:37 AM CT 11/23): make the Locutus capture key on this PC during the installer run he
    double-clicks, and set the review launcher to use it, so review screens read "Locutus capture: ON".
    The key: random, in the user profile outside OneDrive, the install folder and every repo; never shown, printed,
    logged or copied; an existing key is never overwritten (loud WARN, that key is kept). Any failed step leaves
    capture off and says why. Undo: delete the launcher (capture is then off); the key is never deleted here."""
    label = "Locutus capture"
    key = locutus_key_path()
    off = "capture stays OFF; review still works and its screens say so"
    if dry:
        rep.row("INFO", label, f"would make the capture key at {key} (only if none is there) and write "
                f"{', '.join(n for n, _, _ in REVIEW_SURFACES)} in {install_root}")
        return
    problem = _key_place_problem(key, install_root)
    if problem:
        rep.row("FAIL", label, f"key not made: {problem}; {off}")
        return
    try:
        key.parent.mkdir(parents=True, exist_ok=True)
        problem = _key_place_problem(key, install_root)  # again, now that the folder exists and resolves fully
        if problem:
            rep.row("FAIL", label, f"key not made: {problem}; {off}")
            return
        made = make_locutus_key(key)
        if not key.is_file() or not key.read_bytes().strip():
            rep.row("FAIL", label, f"the key file at {key} is empty or not a file; {off}")
            return
    except OSError as exc:
        rep.row("FAIL", label, f"key not made ({type(exc).__name__}: {exc.strerror or exc}); {off}")
        return
    if made:
        rep.row("PASS", "Locutus capture key", f"made at {key} (random; never shown, logged or copied)")
    else:
        rep.row("WARN", "Locutus capture key", f"a key already exists at {key}; NOT overwritten, capture uses that key")
    wrote = []
    for fname, part, script in REVIEW_SURFACES:
        py = env_python(envs / part)
        exe = env_bin(envs / part, script)
        if not exe.exists():
            rep.row("WARN", f"{label} {part}", f"{part} environment not built, so {fname} was not written; {off} there")
            continue
        chk = ("import os,sys;from conclave_locutus_rulings.wiring import capture_state;from pathlib import Path;"
               "s=capture_state();ok=s=='Locutus capture: ON' and bool(Path(os.environ[sys.argv[1]]).read_bytes().strip());"
               "print(s);sys.exit(0 if ok else 3)")
        r = subprocess.run([str(py), "-I", "-c", chk, LOCUTUS_KEY_ENV], capture_output=True, text=True, check=False,
                           env=local_env({LOCUTUS_KEY_ENV: str(key)}))  # only the path; the key is never passed
        if r.returncode != 0:
            why = (r.stdout.strip().splitlines() or r.stderr.strip().splitlines() or ["no output"])[-1][-200:]
            rep.row("FAIL", f"{label} {part}", f"{part} did not read capture ON with the key ({why}); {fname} not written; {off} there")
            continue
        try:
            skip = _write_launcher(install_root / fname, key, exe, envs)
        except OSError as exc:
            skip = f"could not write {fname} ({type(exc).__name__})"
        if skip:
            rep.row("FAIL", f"{label} {part}", f"{skip}; {off} there")
            continue
        wrote.append(fname)
    if wrote:
        rep.row("PASS", label, f"ON in {', '.join(wrote)} ({install_root}): each sets the key for its own window and "
                               "the screens read 'Locutus capture: ON'. Starting the app any other way leaves capture OFF, "
                               "and its screens say so")


def scratch_env(root: Path, environ: dict | None = None, make: bool = True) -> dict[str, str]:
    """Keep pip's download cache and the temp folder on the install volume (IN-11: the C: drive must not fill while the
    install volume has room). Process-only: values go into this process's environment (so pip and the environment builds
    it starts inherit them) unless the person already set them; no user or machine setting is written. Not HF_HOME: the
    readers load models from the default Hugging Face cache at run time, and a setting that lives only in this process
    would hide the installed models from them. Returns what was set."""
    env = os.environ if environ is None else environ
    want = {"PIP_CACHE_DIR": root / "cache" / "pip", "TEMP": root / "tmp", "TMP": root / "tmp", "TMPDIR": root / "tmp"}
    done = {}
    for k, v in want.items():
        if not env.get(k):
            env[k] = str(v)
            done[k] = str(v)
            if make:
                v.mkdir(parents=True, exist_ok=True)
    # huggingface_hub 0.36.2 does not read HF_HUB_DISABLE_SYMLINKS (only the _WARNING one); hf_spoke_run.py is what
    # closes its first-use race, for this volume and for a standard Windows account.
    # exFAT/FAT cannot make symlinks. huggingface_hub probes for that on first use and falls back to plain copies, but
    # the first model download raced that probe on E: and died with [WinError 1] (IN-11 v6c, FormFieldLens). Say it up
    # front: the cache then holds plain files in snapshots/, which the readers load the same way. Process-only.
    if _volume_without_symlinks(root):
        for k, val in (("HF_HUB_DISABLE_SYMLINKS", "1"), ("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")):
            if not env.get(k):
                env[k] = val
                done[k] = val
    return done


def _volume_without_symlinks(root: Path) -> bool:
    """True on a Windows volume that is not NTFS (the same test fetch_code uses for git's 'dubious ownership')."""
    try:
        import fetch_code
    except ImportError:
        spec = importlib.util.spec_from_file_location("fetch_code", HERE / "fetch_code.py")
        fetch_code = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(fetch_code)
    return fetch_code.needs_safe_directory(root)


# ---------------------------------------------------------------- -Only: the parts that were not named
def installed_state(envs: Path, name: str) -> str:
    """How build_part reads what is at <envs>/<name>: "verified" (passed its own verdict and probe), "legacy" (built
    before that marker existed), "unfinished" (BUILDING only, or no marker at all), "set aside" (no environment, only
    kept/failed copies beside it) or "absent" (never installed)."""
    env = envs / name
    if env.exists():
        if (env / VERIFIED).is_file():
            return "verified"
        return "legacy" if (env / "adastra.json").is_file() and not (env / BUILDING).is_file() else "unfinished"
    kinds = ("kept", "failed", "unfinished", "legacy")
    return "set aside" if any(list(envs.glob(f"{name}.{k}-*")) for k in kinds) else "absent"


BUILT_FROM: dict[str, dict[str, str]] = {}  # this run's builds, written into each part's VERIFIED marker
TORCH_BUILD = {"cuda": False}  # this run's CPU/CUDA choice (has_nvidia), set by main


def _digest(*chunks: bytes) -> str:
    h = hashlib.sha256()
    for c in chunks:
        h.update(f"{len(c)}:".encode() + c)
    return h.hexdigest()


def _bytes_of(path: Path) -> bytes:
    return path.read_bytes() if path.is_file() else b"<missing>"


def own_hash_lines(pins: dict[str, str] | None) -> list[str] | None:
    """The hash-checked lines the installer would install these pins with, sorted; None (unknown) when there is no
    list, a hash file of this machine type cannot be read, or a pin has no hash line."""
    if pins is None:
        return None
    try:
        for f in (*SUMS_FILES.get(_plat(WIN, None), ()), "SHA256SUMS_sdist.txt"):
            (LOCKS / f).read_text(encoding="utf-8")
        lines, probs = lock_reqs(pins, CFG_LOCK, WIN, load_sums(WIN))
    except (OSError, ValueError):
        return None
    return None if probs else sorted(ln for ln in lines if not ln.startswith("--"))


def part_hash_lines(part: dict, repo: Path, own: dict[str, str] | None) -> list[str] | None:
    """The SUMS hash lines of every list the part's environments are installed from: its own list, its side_env list
    (platform markers applied as side_envs does), the build tools and, without a test_env, the test tools. None
    (unknown) when any of these is missing or has a pin with no line. A spoke_side_env's hashes are in the spoke's
    own requirements file, which "side list" covers."""
    lists, py = LOCKS / "lists", part["python"]
    sets = [own, read_list(lists / f"_build_tools_py{py}.txt") or None]  # an empty build tools list builds nothing
    if not part.get("test_env"):
        sets.append(read_list(lists / f"_test_tools_py{py}.txt"))
    se = part.get("side_env")
    if se:
        pins = read_list(lists / f"_{se['name']}_cli_py{se['python']}.txt")
        ef = repo / se["engine_file"] if se.get("engine_file") else None
        if pins is not None and ef is not None and ef.is_file():
            skip = "linux" if WIN else "win32"
            gone = {n for n, p in engine_markers(ef).items() if p == skip}
            pins = {n: v for n, v in pins.items() if n not in gone}
        sets.append(pins)
    found = [own_hash_lines(pins) for pins in sets]
    return None if any(lines is None for lines in found) else sorted({ln for lines in found for ln in lines})


def built_from(part: dict, src: Path) -> dict[str, str]:
    """A sha256 of each thing a part's environments and models are built from, as the code and kit ask for it NOW:
    "package list" (its locked list file), "in-repo closure" (the source folders installed and what their pyprojects
    declare), "side list" (side environments), "models" (model steps, pins and the reader's own fetch scripts),
    "hash lines" (the SUMS hashes of every list its environments are installed from; "" = unknown) and, only for a part that installs torch,
    "torch build" (CPU or CUDA)."""
    repo = src / part["repo"]
    own_list = LOCKS / "lists" / f"{part['name']}_py{part['python']}.txt"
    out = {"package list": _digest(_bytes_of(own_list))}
    pins = read_list(own_list)
    torch = "torch" in (pins or {})
    dirs = [a for a in closure(repo, part["roots"]) if a != "-e"] + [str(src / r) for r in part.get("add_repos", [])]
    chunks = []
    for d in dirs:
        folder, _, extras = d.partition("[")
        folder = Path(folder)
        pp = folder / "pyproject.toml"
        proj = tomllib.loads(pp.read_text(encoding="utf-8")).get("project", {}) if pp.is_file() else {}
        asked = {k: proj.get(k) for k in ("dependencies", "optional-dependencies", "entry-points", "scripts", "gui-scripts")}
        chunks.append(json.dumps([folder.relative_to(src).as_posix(), extras, asked], sort_keys=True).encode())
        wanted = list(asked["dependencies"] or [])
        for x in extras.rstrip("]").split(","):
            wanted += (asked["optional-dependencies"] or {}).get(x.strip(), [])
        torch = torch or any(_req_name(r) == "torch" for r in wanted)
    out["in-repo closure"] = _digest(*sorted(chunks))
    hashed = part_hash_lines(part, repo, pins)
    out["hash lines"] = "" if hashed is None else _digest(*(ln.encode() for ln in hashed))
    side = []
    se = part.get("side_env")
    if se:
        side.append(_bytes_of(LOCKS / "lists" / f"_{se['name']}_cli_py{se['python']}.txt"))
        if se.get("engine_file"):
            side.append(_bytes_of(repo / se["engine_file"]))
    if part.get("spoke_side_env"):
        needs = runtime_side_env(repo, part)
        side.append(_bytes_of(needs[0].parent / needs[1]["requirements"]) if needs else b"<no table>")
    if side:
        out["side list"] = _digest(*side)
    if torch or any(re.search(rb"(?im)^[ \t]*torch[ \t]*==", c) for c in side):
        out["torch build"] = _digest(b"CUDA" if TORCH_BUILD["cuda"] else b"CPU")
    steps = part.get("models")
    if steps:
        chunks = [json.dumps(steps, sort_keys=True).encode()]
        pinned = HERE / "models_pinned.json"
        reader = json.loads(pinned.read_text(encoding="utf-8")).get("readers", {}).get(part["name"]) if pinned.is_file() else None
        chunks.append(json.dumps(reader, sort_keys=True).encode())
        spoke = repo / part["roots"][0].split("[")[0]
        scripts = {m["script"] for m in steps if m.get("script")}
        if any(m.get("step") == "pinned_models" for m in steps):
            scripts |= {"scripts/fetch_model.py"} | {m["reader_check"] for m in (reader or {}).get("models", {}).values()
                                                    if m.get("reader_check")}
        chunks += [_bytes_of(spoke / f) for f in sorted(scripts)]
        if any(m.get("step") == "htrlens_models" for m in steps):
            chunks.append(_bytes_of(HERE / "htrlens_models.json"))
        out["models"] = _digest(*chunks)
    return out


def compare_built_from(rep: Report, part: dict, src: Path, env: Path) -> None:
    """A part that is not rebuilt must have been built from what the new code asks for; a difference, or no record to
    compare with, is a FAIL row."""
    try:
        old = json.loads((env / VERIFIED).read_text(encoding="utf-8")).get("built_from") or {}
    except (OSError, ValueError, AttributeError):
        old = {}
    for what, new in built_from(part, src).items():
        was = old.get(what)
        if new and was == new:  # an empty value is "unknown": it never matches
            continue
        shas = f"({was[:12] if was else 'unknown'} vs {new[:12] or 'unknown'})"
        if what == "models":
            rep.row("FAIL", part["name"], f"its model pins differ from, or are unknown for, the ones it was built with "
                    f"{shas}; the model step must re-run: add it to -Only")
        else:
            rep.row("FAIL", part["name"], f"built from a different package list than the new code {shas} [{what}]; "
                    "add it to -Only")


def side_checks(rep: Report, part: dict, src: Path, envs: Path, log: Path) -> None:
    """The side environments of a part that is not rebuilt: the engine still starts and the spoke's warmup still passes
    with the current code, and the current code still asks for the versions that are installed."""
    se = part.get("side_env")
    if se:
        label = f"{part['name']} engine"
        lst = f"_{se['name']}_cli_py{se['python']}.txt"
        own = read_engine_file(src / part["repo"] / se["engine_file"]) if se.get("engine_file") else None
        if own is not None and own != read_list(LOCKS / "lists" / lst):
            rep.row("FAIL", label, f"{se['engine_file']} in the current code no longer equals the list {lst} the engine "
                    f"was built from; rebuild it (-Only {part['name']})")
        elif not engine_runs(envs / f"_{se['name']}_cli", se, log):
            rep.row("FAIL", label, f"{se['check'][0]} does not run (see {log})")
    if part.get("spoke_side_env"):
        label = f"{part['name']} side env"
        needs = runtime_side_env(src / part["repo"], part)
        if needs is None:
            rep.row("FAIL", label, "the current code declares no [side_env] table, so its warmup could not run")
            return
        f, table = needs
        target = Path(table["default_dir"]).expanduser()
        vpy, req, worker = env_python(target), f.parent / table["requirements"], f.parent / table["worker"]
        if not vpy.exists() or not req.is_file() or not worker.is_file():
            rep.row("FAIL", label, f"warmup could not run: {vpy}, {req} and {worker} must all exist")
            return
        left_out = {n for n, pl in engine_markers(req).items() if pl == ("linux" if WIN else "win32")}
        want = {n: v for n, v in (read_engine_file(req) or {}).items() if n not in left_out}
        have_code = ("import importlib.metadata as m, json, re; print(json.dumps({re.sub(r'[-_.]+', '-', "
                     "d.metadata['Name']).lower(): d.version for d in m.distributions()}))")
        r = subprocess.run([str(vpy), "-I", "-c", have_code], env=local_env(), capture_output=True, text=True, check=False)
        try:
            have = json.loads(r.stdout.strip().splitlines()[-1])
        except (IndexError, json.JSONDecodeError):
            rep.row("FAIL", label, f"its installed packages could not be read: {(r.stderr or r.stdout)[-200:]}")
            return
        off = sorted(f"{n}=={v} (installed {have.get(n, 'nothing')})" for n, v in want.items() if have.get(n) != v)
        if off or not want:
            rep.row("FAIL", label, f"the current code's {table['requirements']} does not match what is installed: "
                    f"{', '.join(off[:4]) or 'no exact pins in it'}; rebuild it (-Only {part['name']})")
        elif not side_warmup(vpy, worker, envs / "_logs" / f"{part['name']}.warmup_response.json", log):
            rep.row("FAIL", label, f"its warmup failed with the current code (see {log})")


def recorded_reader(envs: Path, name: str) -> dict:
    try:
        doc = json.loads((envs / "reader_envs.json").read_text(encoding="utf-8"))
        return next((e for e in doc.get("readers", []) if e.get("part") == name), {})
    except (OSError, ValueError, AttributeError):
        return {}


def check_part(rep: Report, part: dict, src: Path, envs: Path, local: set[str]) -> dict | None:
    """A part that is installed and NOT named in -Only now runs the new code (editable install), so its import probe and
    warmup checks run against it. Nothing is rebuilt, installed or removed. Anything that breaks or cannot run is a FAIL
    row. Returns the reader record entry to write (readers only)."""
    name = part["name"]
    env, repo = envs / name, src / part["repo"]
    py, log = env_python(env), envs / "_logs" / f"{name}.check.log"
    before, held = rep.fails, rep.holds
    prior = recorded_reader(envs, name) if is_reader(part) else {}
    was = prior.get("status_before_check") or prior.get("status")  # what its own build said, not an earlier check
    entry = None
    try:
        if installed_state(envs, name) == "unfinished":
            rep.row("FAIL", name, f"not checked: {env} is a build that did not finish")
        elif not repo.is_dir():
            rep.row("FAIL", name, f"not checked: source folder missing: {repo}")
        elif not py.exists():
            rep.row("FAIL", name, f"not checked: its Python is missing: {py}")
        else:
            log.parent.mkdir(parents=True, exist_ok=True)
            must_import(rep, part, py)
            share_load(rep, part, py)
            probe(rep, part, repo, py, local, log)
            for m in part.get("models", []):
                if m.get("step") == "spacy_model" and not spacy_pin_ok(py, m["name"], log):
                    rep.row("FAIL", f"{name} model", f"{m['name']} does not match the current code's pin (see {log})")
            side_checks(rep, part, src, envs, log)
            compare_built_from(rep, part, src, env)
            if part.get("harness_from"):
                harness(rep, part, envs, py, log)
        if is_reader(part):
            entry = reader_entry(rep, part, envs, was if was in ("PASS", "HOLD") else "HOLD")
            if entry["status"] != "FAIL":
                host_selftest(rep, [entry], envs)
                if str(entry["host_selftest"]).startswith("NOT_RUN"):
                    rep.row("FAIL", f"{name} reader host", f"warmup check could not run: {entry['host_selftest']}")
    except (Exception, SystemExit) as exc:  # noqa: BLE001 - closure() stops with SystemExit; a check that cannot run is never silent
        rep.row("FAIL", name, f"the check could not run ({type(exc).__name__}: {exc})")
    broke = rep.fails > before
    if entry is not None:
        entry["built_at"] = prior.get("built_at", entry["built_at"])
        entry["status"] = "FAIL" if broke else was or "HOLD"  # a check never raises what the build said
        if broke and was:
            entry["status_before_check"] = was
    done = "checked only (not rebuilt)"
    if broke:
        rep.row("FAIL", name, f"{done}: broken or not checkable with the current code (rows above); re-run with -Only {name}")
    elif was == "FAIL":
        rep.row("HOLD", name, f"{done}: its checks pass, but its own build ended FAIL and its reader record stays FAIL")
    elif rep.holds == held:
        rep.row("PASS", name, f"{done}: imports and warmup pass with the current code")
    else:
        rep.row("HOLD", name, f"{done}: see the HOLD rows above")
    return entry


def print_test_env_names(cfg: dict, part_name: str, out=None) -> int:
    """The names the installer installs in a part's locked test environment ON THIS MACHINE: the list passed through the
    same platform filtering (Linux-only packages dropped on Windows, Windows extras added) and the same hash check. Used
    by the test-env launcher to say whether the kept environment is complete; a raw list would name Linux-only packages."""
    out = out or sys.stdout
    part = next((p for p in cfg["parts"] if p["name"] == part_name and p.get("test_env")), None)
    if part is None:
        print(f"{part_name} is not a part with a locked test environment", file=sys.stderr)
        return 1
    CFG_LOCK.update(cfg)
    pins = read_list(LOCKS / "lists" / part["test_env"]["list"])
    if pins is None:
        print(f"no list {part['test_env']['list']}", file=sys.stderr)
        return 1
    lines, probs = lock_reqs(pins, cfg, WIN, load_sums(WIN))
    if probs:
        print("; ".join(probs), file=sys.stderr)
        return 1
    for ln in lines:
        if not ln.startswith("--"):
            print(_norm(ln.split("==")[0]), file=out)
    return 0


def rerun_line(failed: list[str], held: list[str], fails: int, envs: Path, src: Path) -> str:
    """One line before the result line: every part that ended FAIL or HOLD, and the exact command that re-runs only
    the FAIL parts into the same install folder (every other environment and saved model is reused; an environment
    being rebuilt is set aside, never deleted). FAIL rows outside a part (the reader record, home copies) are
    counted, so a run whose FAILs are not all part FAILs never reads as covered by the command."""
    root = envs.parent
    other = fails - len(failed) if fails > len(failed) else 0
    cmd = (f'"Install AdAstra.cmd" -InstallRoot "{root}" -Src "{src}" -Only {",".join(failed)}' if failed
           else "none needed (no part ended FAIL)")
    return (f"NESTEGG-PARTS RE-RUN: FAIL parts: {','.join(failed) or 'none'}; HOLD parts: {','.join(held) or 'none'}"
            + (f"; {other} FAIL row(s) outside any part (see above; not fixed by re-running a part)" if other else "")
            + f"; re-run only the FAIL parts: {cmd}"
            + (" (add any of -NoDesktop, -Bundle, -ReadersOn, -Customized the first run used)" if failed else ""))


def main(argv: list[str] | None = None) -> int:
    ce.utf8_stdout()
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", type=Path, required=True)
    ap.add_argument("--envs", type=Path, required=True)
    ap.add_argument("--root", type=Path, default=None, help="install root for learning folders (default: the folder above --envs)")
    ap.add_argument("--only", default="")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--print-test-env-names", metavar="PART", default="",
                    help="print the package names this machine's installer would install in PART's locked test environment, one per line, and stop (nothing is installed)")
    ap.add_argument("--keep-test-env", action="store_true",
                    help="leave the part's locked test environment in place after its tests (default: removed, Decision 50 A)")
    a = ap.parse_args(argv)
    KEEP_TEST_ENV["on"] = a.keep_test_env
    cfg = json.loads((HERE / "parts.json").read_text(encoding="utf-8"))
    if a.print_test_env_names:
        return print_test_env_names(cfg, a.print_test_env_names)
    only = {s.strip() for s in a.only.split(",") if s.strip()}
    parts = [p for p in cfg["parts"] if not only or p["name"] in only]
    unknown = only - {p["name"] for p in cfg["parts"]}
    rep = Report()
    for u in sorted(unknown):
        rep.row("FAIL", u, "not a part in parts.json")
    gpu = False if a.dry_run else has_nvidia()
    TORCH_BUILD["cuda"] = gpu
    print(f"Nestegg phase 3 (parts): {len(parts)} parts, machine: {PLAT}, torch build: {'CUDA' if gpu else 'CPU'}"
          f"{'  [DRY RUN]' if a.dry_run else ''}")
    if PLAT not in SUMS_FILES:
        rep.row("FAIL", "machine type", f"{PLAT} has no measured hash lists (known: {', '.join(SUMS_FILES)}); "
                                        "nothing installed, so nothing comes from the open index")
        print(f"NESTEGG-PARTS: FAIL {rep.fails}, HOLD {rep.holds}, PASS {rep.passes}")
        return 1
    own = LOCKS / SUMS_FILES[PLAT][0]
    rep.row("INFO" if own.is_file() else "FAIL", "hash list", f"{PLAT}: {own}" if own.is_file() else
            f"{own} is not in this kit (the package accounting thread supplies it); every part is 'not locked'")
    # Every import outside the part's own packages is checked in the part's environment, including names from the
    # five repos (Jake 11/22: anything referenced is part of the build). A Conclave part that imports locutus,
    # obsidian or another conclave_* distribution must have it installed, or the probe names it as a FAIL.
    try:
        sums = load_sums(WIN)
    except (OSError, ValueError) as exc:  # no hashes at all: nothing installs from a list, and every checked part FAILs
        rep.row("FAIL", "hash list", f"a SHA256SUMS file could not be read ({exc})")
        sums = {}
    CFG_LOCK.update(cfg)
    INSTALL_ROOT["root"] = a.root or a.envs.parent
    tools = add_prereq_paths(INSTALL_ROOT["root"])
    if tools:
        print(f"tool folders phase 1 recorded, put on PATH (this process only): {os.pathsep.join(tools)}")
    sc = scratch_env(INSTALL_ROOT["root"], make=not a.dry_run)
    if sc:
        print(f"scratch folders (this process only): pip cache {sc.get('PIP_CACHE_DIR', 'as set')}, temp {sc.get('TEMP', 'as set')}")
    PROBE_CFG.update(cfg.get("probe", {}))
    readers = []
    failed_parts: list[str] = []  # the end line names them, with the command that re-runs only those
    held_parts: list[str] = []
    rows_in_parts = 0  # FAIL rows that belong to a part: the end line counts only the others as "outside any part"
    for p in parts:
        f0, h0 = rep.fails, rep.holds
        build_part(rep, p, cfg, a.src, a.envs, a.dry_run, gpu, set(), sums)
        rows_in_parts += rep.fails - f0
        if rep.fails > f0:
            failed_parts.append(p["name"])
        elif rep.holds > h0:
            held_parts.append(p["name"])
        if is_reader(p) and not a.dry_run:  # a failed build is recorded as FAIL, never left on its last good entry
            outcome = "FAIL" if rep.fails > f0 else "HOLD" if rep.holds > h0 else "PASS"
            readers.append(reader_entry(rep, p, a.envs, outcome))
    checked_readers: list[dict] = []
    checked = "would check" if a.dry_run else "checked only"  # a dry run checks nothing
    rebuilt = "would rebuild" if a.dry_run else "rebuilt"
    modes: dict[str, list[str]] = {rebuilt: [], "rebuild failed": [], checked: [], "check failed": [], "not installed": []}
    if only:  # every other installed part now runs the new code too: check it, without rebuilding it
        for p in parts:
            bad = p["name"] in failed_parts
            modes["rebuild failed" if bad else rebuilt].append(p["name"])
            if not a.dry_run:
                rep.row("INFO", p["name"], "rebuild FAILED (see its rows above)" if bad else "rebuilt")
        for p in (p for p in cfg["parts"] if p["name"] not in only):
            state = installed_state(a.envs, p["name"])
            if state == "absent":
                modes["not installed"].append(p["name"])
                rep.row("INFO", p["name"], "not installed: nothing to check")
                continue
            f0, h0 = rep.fails, rep.holds
            if state == "set aside":
                rep.row("FAIL", p["name"], "not checked: only set-aside copies are left, no environment is in use")
            elif a.dry_run and state == "unfinished":
                rep.row("FAIL", p["name"], f"not checked: {a.envs / p['name']} is a build that did not finish")
            elif a.dry_run:
                rep.row("TODO", p["name"], "would be checked only (import probe and warmup), not rebuilt")
                modes[checked].append(p["name"])
                continue
            else:
                entry = check_part(rep, p, a.src, a.envs, set())
                if entry:
                    checked_readers.append(entry)
            rows_in_parts += rep.fails - f0
            if rep.fails > f0:
                modes["check failed"].append(p["name"])
                failed_parts.append(p["name"])
            else:
                modes[checked].append(p["name"])
                if rep.holds > h0:
                    held_parts.append(p["name"])
    if not only:
        learning_folders(rep, cfg, a.root or a.envs.parent, a.dry_run)
    if readers:
        host_selftest(rep, readers, a.envs)
    if readers or checked_readers:
        record = write_reader_envs(a.envs, readers + checked_readers)
        rep.row("INFO", "reader record", f"{record}: {len(readers) + len(checked_readers)} reader environments")
        if readers:  # as before, only a run that built a reader may turn the setting on
            turn_on_reader_envs(rep, record, a.envs, parts, a.dry_run)
    if not only or "workbench" in only:
        locutus_capture(rep, a.envs, INSTALL_ROOT["root"], a.dry_run)
    if HOME_GAPS:
        rep.row("FAIL", "home copy", f"{len(HOME_GAPS)} placed file(s) have no home copy (FAIL rows above, e.g. "
                                     f"{', '.join(HOME_GAPS[:3])}); free space on the home copy's drive and run again")
    if only:
        print("NESTEGG-PARTS-ONLY: " + "; ".join(f"{k} {len(v)}: {','.join(v) or 'none'}" for k, v in modes.items()))
    print(rerun_line(failed_parts, held_parts, len(failed_parts) + rep.fails - rows_in_parts, a.envs, a.src))
    counts = f"HOLD {rep.holds}, PASS {rep.passes}"
    if rep.fails:
        print(f"NESTEGG-PARTS: FAIL {rep.fails}, {counts}")
    elif rep.holds:
        print(f"NESTEGG-PARTS: {counts} (not a clean install: each HOLD is installed but waits on a measurement or Jake's decision)")
    else:
        print(f"NESTEGG-PARTS: PASS {rep.passes}")
    return 1 if rep.fails else (2 if rep.holds else 0)


if __name__ == "__main__":
    sys.exit(main())
