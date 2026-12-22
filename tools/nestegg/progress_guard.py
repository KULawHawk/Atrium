"""Progress-based hang guard for dev tools (RUN-3: no wall-clock cap on work that is still making progress).

The old fixed timeout becomes the QUIET PERIOD: a run is stopped only after that many seconds with NO sign of
progress. Progress means any of:
  * the captured stdout/stderr (or another caller-given signature) changed,
  * the process tree's CPU time rose by at least CPU_FLOOR of one core over a SAMPLE_S window.
An unreadable CPU reading is never progress, and sub-floor jitter is never progress (a guard that resets on jitter
never fires: a livelock). If no CPU probe can be built (no psutil, not Linux) a loud note says the guard then
watches output only. Known limit: a busy loop that prints nothing and burns CPU counts as alive.

Capture uses anonymous tempfile.TemporaryFile (no name, nothing to delete, SEC-8). A quiet stop kills only the
process tree this module started and raises subprocess.TimeoutExpired, so every caller keeps its loud FAIL path.
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

CPU_FLOOR = 0.01      # fraction of one core that counts as progress
SAMPLE_S = 10.0       # CPU is compared over windows at least this long
POLL_S = 1.0


def _say(msg: str) -> None:
    print(msg, file=sys.stderr, flush=True)


def _import_psutil():
    try:
        import psutil
        return psutil
    except ImportError:
        return None


def _proc_children_linux(pid: int) -> list[int]:
    out, todo = [pid], [pid]
    while todo:
        cur = todo.pop()
        try:
            for tid in os.listdir(f"/proc/{cur}/task"):
                kids = Path(f"/proc/{cur}/task/{tid}/children").read_text().split()
                for k in kids:
                    out.append(int(k))
                    todo.append(int(k))
        except (OSError, ValueError):
            continue
    return out


def _proc_cpu_linux(pid: int) -> float | None:
    try:
        parts = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
        return (int(parts[11]) + int(parts[12])) / os.sysconf("SC_CLK_TCK")
    except (OSError, ValueError, IndexError):
        return None


def tree_cpu_seconds(pid: int, psutil_mod=None) -> float | None:
    """CPU seconds used so far by pid and its descendants. None when it cannot be read (never progress)."""
    ps = psutil_mod if psutil_mod is not None else _import_psutil()
    if ps is not None:
        try:
            root = ps.Process(pid)
            total = 0.0
            for p in [root, *root.children(recursive=True)]:
                try:
                    t = p.cpu_times()
                    total += t.user + t.system
                except ps.Error:
                    continue
            return total
        except ps.Error:
            return None
    if sys.platform.startswith("linux"):
        vals = [_proc_cpu_linux(p) for p in _proc_children_linux(pid)]
        vals = [v for v in vals if v is not None]
        return sum(vals) if vals else None
    return None


def cpu_probe_available(psutil_mod=None) -> bool:
    return (psutil_mod if psutil_mod is not None else _import_psutil()) is not None or sys.platform.startswith("linux")


class QuietGuard:
    """tick() returns True once quiet_s seconds have passed with no progress."""

    def __init__(self, quiet_s: float, clock=time.monotonic, floor: float = CPU_FLOOR, sample_s: float = SAMPLE_S,
                 what: str = "run", say=_say):
        if not (quiet_s > 0):
            raise ValueError(f"the quiet period must be above zero seconds, not {quiet_s!r}")
        self.quiet_s, self.clock, self.floor, self.sample_s, self.what, self.say = quiet_s, clock, floor, sample_s, what, say
        now = clock()
        self.start = self.last = self.last_note = now
        self.sig = None
        self.cpu_t, self.cpu_v = now, None

    def tick(self, signature=None, cpu: float | None = None) -> bool:
        now = self.clock()
        if signature != self.sig:
            if self.sig is not None or signature is not None:
                self.last = now
            self.sig = signature
        if cpu is not None:
            if self.cpu_v is None:
                self.cpu_t, self.cpu_v = now, cpu
            elif now - self.cpu_t >= self.sample_s:
                if (cpu - self.cpu_v) / (now - self.cpu_t) >= self.floor:
                    self.last = now
                self.cpu_t, self.cpu_v = now, cpu
        if now - self.last >= self.quiet_s:
            return True
        if now - self.start >= self.quiet_s and now - self.last_note >= self.quiet_s:
            self.last_note = now
            self.say(f"{self.what}: still running after {now - self.start:.0f} s; progress seen {now - self.last:.0f} s "
                     f"ago (stops only after {self.quiet_s:.0f} s with none)")
        return False


def _kill_tree(proc, psutil_mod=None) -> None:
    """Kill only the process this module started and its descendants."""
    ps = psutil_mod if psutil_mod is not None else _import_psutil()
    if ps is not None:
        try:
            root = ps.Process(proc.pid)
            for c in root.children(recursive=True):
                try:
                    c.kill()
                except ps.Error:
                    pass
        except ps.Error:
            pass
    try:
        proc.kill()
    except OSError:
        pass


def run_guarded(argv: list[str], quiet_s: float, env=None, text: bool = False, what: str | None = None,
                clock=time.monotonic, sleep=time.sleep, poll_s: float = POLL_S, popen=subprocess.Popen,
                cpu_probe=None, psutil_mod=None, say=_say) -> subprocess.CompletedProcess:
    """Like subprocess.run(argv, capture_output=True, timeout=quiet_s), but quiet_s is a QUIET period.

    Raises subprocess.TimeoutExpired only when the run showed no progress for quiet_s seconds.
    """
    what = what or Path(str(argv[0])).name
    guard = QuietGuard(quiet_s, clock=clock, what=what, say=say)
    if cpu_probe is None:
        if cpu_probe_available(psutil_mod):
            cpu_probe = lambda pid: tree_cpu_seconds(pid, psutil_mod)  # noqa: E731
        else:
            say(f"{what}: no CPU reading is available here (psutil missing); the guard watches output only, so it "
                f"acts like a {quiet_s:.0f} s quiet period on output")
            cpu_probe = lambda pid: None  # noqa: E731
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
        proc = popen(argv, stdout=out, stderr=err, env=env)
        while True:
            rc = proc.poll()
            if rc is not None:
                break
            out.flush(), err.flush()
            sig = (os.fstat(out.fileno()).st_size, os.fstat(err.fileno()).st_size)
            if guard.tick(sig, cpu_probe(proc.pid)):
                _kill_tree(proc, psutil_mod)
                try:
                    proc.wait(timeout=30)
                except Exception:
                    pass
                raise subprocess.TimeoutExpired(argv, quiet_s)
            sleep(poll_s)
        out.seek(0), err.seek(0)
        o, e = out.read(), err.read()
    if text:
        o, e = o.decode("utf-8", "replace"), e.decode("utf-8", "replace")
    return subprocess.CompletedProcess(argv, rc, o, e)
