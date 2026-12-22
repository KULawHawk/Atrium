"""GUI-02: does the installed Workbench shortcut really open the Workbench on this PC?

  python -I shortcut_start_check.py --root <InstallRoot> [--which desktop|start] [--wait 90] [--dry-run]

Phase 4 (install_finish.py) makes the shortcuts and proves the Workbench starts headless. This is the other half,
the one a person does: click the shortcut. It does it for them, once, and shows the window, then closes only what it
opened.

  1. The shortcut file (Desktop by default, or the Start menu folder "Ad Astra") exists, and the Windows shell says
     where it points.
  2. That target is a launcher inside the install root that this installer wrote (its mark is in the file), and the
     program the launcher starts exists inside the Workbench environment.
  3. The launcher is started the way a click starts it, with a private single-instance key so a Workbench the person
     already has open is never taken over or closed.
  4. A new process from the Workbench environment shows a window with a title, within the hang guard (RUN-3: a guard
     against a hang, not a time cap on a slow start).
  5. Only the processes that did not exist before the launch, and run from the Workbench environment, are stopped;
     they must be gone afterwards. A leftover is a FAIL, never a quiet pass.

One result line: `GUI-02 PASS` or `GUI-02 FAIL: <first failing check>`. Exit 0 / 1. A dry run prints what it would do
and never a PASS line (DEC-18). Windows only: anywhere else it says so and FAILs (no false OK).
Never: a key read, a Windows setting changed, a file deleted, a process that was already running touched
(SEC-1, SEC-8, SEC-9).
"""

from __future__ import annotations

import argparse
import importlib.util
import math
import os
import re
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
WIN = os.name == "nt"
DEFAULT_WAIT_S = 90   # QUIET period (RUN-3): the window wait stops only after this long with no progress
GONE_WAIT_S = 20
NAME = "Ad Astra Workbench"
TAG = "GUI-02"
INSTANCE_ENV = "CONCLAVE_WORKBENCH_INSTANCE_KEY"


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


pg = _load("nestegg_progress_guard_gui02", HERE / "progress_guard.py")
fin = _load("nestegg_install_finish_gui02", HERE / "install_finish.py")
ip = fin.ip
Report = fin.Report

_START_RE = re.compile(r'^\s*start\s+""\s+"([^"]+)"', re.IGNORECASE | re.MULTILINE)

# values go in as environment variables only, never into the script text (same rule as install_finish's shell)
_PS_LIST = ("$d = $env:ADASTRA_ENVDIR; Get-CimInstance Win32_Process | Where-Object { $_.ExecutablePath -and "
            "$_.ExecutablePath.StartsWith($d, [StringComparison]::OrdinalIgnoreCase) } | ForEach-Object { "
            "$p = Get-Process -Id $_.ProcessId -ErrorAction SilentlyContinue; "
            "\"$($_.ProcessId)`t$($_.ExecutablePath)`t$($p.MainWindowTitle)\" }")
# every process as "pid<TAB>parent pid<TAB>creation time (FILETIME ticks)"; the ownership walk is done in Python (_owned_from_table) so it can be tested
_PS_TREE = ("Get-CimInstance Win32_Process | ForEach-Object { if ($_.CreationDate) { "
            "\"$($_.ProcessId)`t$($_.ParentProcessId)`t$($_.CreationDate.ToFileTimeUtc())\" } }")


def _parse_table(text: str) -> dict[int, tuple[int, int]]:
    """pid -> (parent pid, creation ticks). A line with anything missing or not a whole number is dropped, never guessed."""
    out: dict[int, tuple[int, int]] = {}
    for ln in text.splitlines():
        parts = ln.strip().split("\t")
        if len(parts) == 3 and all(x.isdigit() for x in parts):
            out[int(parts[0])] = (int(parts[1]), int(parts[2]))
    return out


_SLACK = 20_000_000          # 2 s in FILETIME ticks: the launch window is read from this machine's clock, creation times from WMI


def _filetime_now() -> int:
    return int((time.time() + 11644473600) * 10_000_000)


def _owned_from_table(table: dict[int, tuple[int, int]], root: int | None, window: tuple[int, int] | None, pids: list[int]) -> list[int]:
    """Of ``pids``, those that descend from the launcher ``root`` (the cmd.exe this check started with ``start`` and no /wait, so
    it is usually already gone). ``window`` = (before, after) the Popen, in creation-time ticks: the real root was created inside it.
    Rules, each failing closed (anything missing or unreadable = NOT owned):
    - a hop to an ordinary parent needs that parent present and strictly OLDER than its child (a reused pid is newer);
    - a hop to ``root`` while the root is still running needs the process now holding that pid to have been created inside the window
      (the real one) and to be older than the child;
    - a hop to ``root`` after it exited needs the child created no earlier than the window start AND before any process now holding that
      pid was created (so a reused root pid cannot adopt strangers)."""
    if root is None or window is None:
        return []
    lo, hi = window[0] - _SLACK, window[1] + _SLACK
    holder = table.get(root)
    alive = holder is not None and lo <= holder[1] <= hi
    out = []
    for w in pids:
        cur, hops = w, 0
        while cur in table and hops < 64:
            parent, born = table[cur]
            if parent == root:
                if alive:
                    ok = holder[1] < born
                else:
                    ok = born >= lo and (holder is None or born < holder[1])
                if ok and cur != root:
                    out.append(w)
                break
            if parent not in table or table[parent][1] >= born:
                break                                   # parent gone, unread, or not older than its child (pid reuse)
            cur, hops = parent, hops + 1
    return sorted(set(out))


_PS_STOP = ("foreach ($i in ($env:ADASTRA_PIDS -split ',')) { if ($i -match '^[0-9]+$') { "
            "Stop-Process -Id ([int]$i) -Force -ErrorAction SilentlyContinue } }")


class WindowsProcs:
    """What is running from the Workbench environment, a way to start the launcher, and a way to stop given PIDs."""

    def __init__(self, shell) -> None:
        self.shell = shell
        self.root_pid: int | None = None
        self.window: tuple[int, int] | None = None     # creation-time ticks just before and just after the launcher started

    def owned(self, pids: list[int]) -> list[int]:
        """Of ``pids``, only those that descend from the launcher process this check started (never a Workbench someone else opened)."""
        if self.root_pid is None or self.window is None or not pids:
            return []
        r = self.shell._ps(_PS_TREE, {})
        if r.returncode != 0:
            raise OSError(f"the process parents could not be read ({r.stderr.strip()[-200:]})")
        return _owned_from_table(_parse_table(r.stdout), self.root_pid, self.window, [int(p) for p in pids])

    def snapshot(self, envdir: Path) -> dict[int, tuple[str, str]]:
        r = self.shell._ps(_PS_LIST, {"ADASTRA_ENVDIR": str(envdir).rstrip("\\") + "\\"})
        if r.returncode != 0:
            raise OSError(f"the process list could not be read ({r.stderr.strip()[-200:]})")
        out: dict[int, tuple[str, str]] = {}
        for ln in r.stdout.splitlines():
            parts = ln.rstrip("\r\n").split("\t")
            if len(parts) >= 2 and parts[0].strip().isdigit():
                out[int(parts[0])] = (parts[1], parts[2] if len(parts) > 2 else "")
        return out

    def launch(self, target: Path, env: dict) -> None:
        lo = _filetime_now()
        proc = subprocess.Popen(["cmd.exe", "/c", str(target)], env=env, cwd=str(target.parent), stdin=subprocess.DEVNULL,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        self.root_pid, self.window = proc.pid, (lo, _filetime_now())

    def stop(self, pids: list[int]) -> None:
        self.shell._ps(_PS_STOP, {"ADASTRA_PIDS": ",".join(str(int(p)) for p in pids)})


def _wait_arg(text: str) -> float:
    """--wait must be a finite number above zero: nan, inf or 0 would turn the hang guard off or make it fire at once."""
    try:
        v = float(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"{text!r} is not a number") from None
    if not math.isfinite(v) or v <= 0:
        raise argparse.ArgumentTypeError(f"{text!r} must be a finite number of seconds above zero")
    return v


def launcher_exe(text: str) -> str | None:
    """The program a Nestegg launcher starts: the first `start "" "<exe>"` line, else None."""
    m = _START_RE.search(text)
    return m.group(1) if m else None


def _inside(child: Path, parent: Path) -> bool:
    try:
        Path(os.path.normcase(str(child))).relative_to(Path(os.path.normcase(str(parent))))
        return True
    except ValueError:
        return False


def check(rep: Report, lay, shell, procs, which: str = "desktop", wait_s: float = DEFAULT_WAIT_S, dry: bool = False,
          sleep=time.sleep, clock=time.monotonic, poll_s: float = 1.0, on_windows: bool | None = None,
          cpu_probe=None) -> str | None:
    """Runs the five checks. Returns None on PASS, else the first failing check's text (rows are printed as it goes)."""
    first: list[str] = []

    def fail(what: str, why: str) -> None:
        rep.row("FAIL", what, why)
        if not first:
            first.append(f"{what}: {why}")

    if not math.isfinite(wait_s) or wait_s <= 0:
        fail("wait", f"the hang guard must be a finite number of seconds above zero, not {wait_s!r}")
        return first[0]
    if not (WIN if on_windows is None else on_windows):
        fail("platform", "shortcuts and their windows exist only on Windows; nothing was checked")
        return first[0]
    try:
        programs, desk = shell.folders()
    except OSError as exc:
        fail("shortcut folders", str(exc))
        return first[0]
    lnk = (desk if which == "desktop" else programs / "Ad Astra") / f"{NAME}.lnk"
    # 1. the shortcut
    if not lnk.is_file():
        fail("shortcut", f"{lnk} is missing (run the installer's finish phase to put it back)")
        return first[0]
    try:
        target = shell.target(lnk)
    except OSError as exc:
        fail("shortcut target", f"{lnk} could not be read ({exc})")
        return first[0]
    if not target:
        fail("shortcut target", f"{lnk} points at nothing")
        return first[0]
    tgt = Path(target)
    rep.row("PASS", "shortcut", f"{lnk} -> {tgt}")
    # 2. the launcher it points at
    if not _inside(tgt, lay.root):
        fail("launcher", f"{tgt} is outside the install root {lay.root}; this check only starts what the installer wrote")
        return first[0]
    if not tgt.is_file():
        fail("launcher", f"{tgt} does not exist")
        return first[0]
    text = tgt.read_text(encoding="utf-8", errors="replace")
    if ip.LAUNCHER_MARK not in text and fin.BIN_MARK not in text:
        fail("launcher", f"{tgt} was not written by the Nestegg installer (no mark); not started")
        return first[0]
    exe = launcher_exe(text)
    envdir = lay.envs / "workbench"
    if not exe:
        fail("launcher", f"{tgt} has no `start \"\" \"<program>\"` line, so the program it starts cannot be checked")
        return first[0]
    if not _inside(Path(exe), envdir):
        fail("launcher", f"it starts {exe}, which is not in the Workbench environment {envdir}")
        return first[0]
    if not Path(exe).is_file():
        fail("launcher", f"it starts {exe}, which does not exist (the Workbench part is not installed)")
        return first[0]
    rep.row("PASS", "launcher", f"{tgt} starts {exe}")
    if dry:
        rep.row("TODO", "start", f"would start {tgt}, wait for a Workbench window (stops only after {wait_s:.0f}s with no progress), then stop only "
                                 "the new Workbench processes")
        return first[0] if first else None
    # 3. start it the way a click does
    try:
        before = procs.snapshot(envdir)
    except OSError as exc:
        fail("process list", str(exc))
        return first[0]
    env = dict(os.environ, **{INSTANCE_ENV: f"adastra-shortcut-check-{os.getpid()}", "PYTHONUTF8": "1"})
    env.pop("PYTHONPATH", None)
    try:
        procs.launch(tgt, env)
    except OSError as exc:
        fail("start", f"{tgt} could not be started ({exc})")
        return first[0]
    # 4. a new process with a window title
    t0 = clock()
    seen: dict[int, tuple[str, str]] = {}
    shown: tuple[int, str] | None = None
    foreign: list[int] = []
    if cpu_probe is None:
        def cpu_probe(pids):
            vals = [pg.tree_cpu_seconds(p) for p in pids]
            vals = [v for v in vals if v is not None]
            return sum(vals) if vals else None
        if not pg.cpu_probe_available():
            print("GUI-02: no CPU reading is available (psutil missing); the window wait acts like a fixed "
                  f"{wait_s:.0f}s quiet period once the process starts", file=sys.stderr, flush=True)
    guard = pg.QuietGuard(wait_s, clock=clock, what="GUI-02 window wait")
    while True:
        try:
            now = procs.snapshot(envdir)
        except OSError as exc:
            fail("process list", str(exc))
            break
        new = {p: v for p, v in now.items() if p not in before}
        owned_of = getattr(procs, "owned", None)      # a process list without an owner answer treats every new process as ours
        try:
            mine = set(owned_of(sorted(new))) if owned_of else set(new)
        except OSError as exc:
            fail("process list", str(exc))
            break
        seen = {p: v for p, v in new.items() if p in mine}   # progress, a window and the stop all use OUR processes only
        foreign = sorted(set(new) - mine)
        shown = next(((p, v[1]) for p, v in seen.items() if v[1].strip()), None)
        # progress = the first new process appearing, or the new processes' CPU rising; never the clock alone
        if shown or guard.tick(bool(seen), cpu_probe(sorted(seen)) if seen else None):
            break
        sleep(poll_s)
    if shown:
        rep.row("PASS", "window", f"the Workbench window '{shown[1]}' opened (pid {shown[0]}) "
                                  f"{clock() - t0:.0f}s after the shortcut's launcher started")
    elif not first:
        how = (f"{len(seen)} new Workbench process(es) started but none showed a window" if seen
               else "no new Workbench process appeared")
        fail("window", f"{how}; no progress for {wait_s:.0f}s (hang guard)")
    if foreign:
        rep.row("WARN", "other processes", f"{len(foreign)} new process(es) {foreign} appeared from the Workbench folder but are not "
                                           "descendants of the launcher this check started; they are left running")
    # 5. stop only what we started, and prove it is gone
    if seen:
        procs.stop(sorted(seen))
        t1 = clock()
        left: list[int] = sorted(seen)
        while clock() - t1 < GONE_WAIT_S:
            try:
                now = procs.snapshot(envdir)
            except OSError as exc:
                fail("process list", str(exc))
                return first[0]
            left = sorted(p for p in seen if p in now)
            if not left:
                break
            sleep(poll_s)
        if left:
            fail("cleanup", f"these Workbench processes this check started are still running: {left}")
        else:
            rep.row("PASS", "cleanup", f"stopped {len(seen)} process(es) this check started; nothing else touched")
    return first[0] if first else None


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="GUI-02: the installed Workbench shortcut opens the Workbench")
    ap.add_argument("--root", type=Path, required=True)
    ap.add_argument("--which", choices=("desktop", "start"), default="desktop")
    ap.add_argument("--wait", type=_wait_arg, default=DEFAULT_WAIT_S, help="quiet period in seconds with no progress before the window wait gives up (default 90)")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args(argv)
    lay = fin.Layout(a.root)
    rep = Report()
    print(f"{TAG}: the {a.which} shortcut '{NAME}' on this PC, install root {lay.root}"
          f"{'  [DRY RUN]' if a.dry_run else ''}")
    problem = check(rep, lay, fin.SHELL, WindowsProcs(fin.SHELL), a.which, a.wait, a.dry_run)
    if problem:
        print(f"{TAG} FAIL: {problem}")
        return 1
    if a.dry_run:
        print(f"{TAG}: DRY RUN, nothing was started (see the TODO row)")
        return 0
    print(f"{TAG} PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
