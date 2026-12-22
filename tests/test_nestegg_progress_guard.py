"""progress_guard.py (RUN-3): a progressing run is never stopped; a hung one is. Fake clock, no real waiting."""

from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

NESTEGG = Path(__file__).resolve().parents[1] / "tools" / "nestegg"


def _load(name: str, rel: str):
    spec = importlib.util.spec_from_file_location(name, NESTEGG / rel)
    m = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = m
    spec.loader.exec_module(m)
    return m


pg = _load("nestegg_progress_guard_t", "progress_guard.py")


class Clock:
    def __init__(self) -> None:
        self.t = 0.0

    def now(self) -> float:
        return self.t

    def sleep(self, s: float) -> None:
        self.t += s


class FakeProc:
    """Runs `life` seconds of fake time; writes `rate` bytes of output per second while alive (0 = silent)."""

    def __init__(self, clk: Clock, life: float, rate: int, out) -> None:
        self.clk, self.life, self.rate, self.out, self.pid, self.killed = clk, life, rate, out, 4242, False
        self.t0, self.written = clk.t, 0

    def poll(self):
        if self.killed:
            return -9
        if self.rate:
            want = int((self.clk.t - self.t0) * self.rate)
            self.out.write(b"x" * (want - self.written))
            self.written = want
        return 0 if self.clk.t - self.t0 >= self.life else None

    def kill(self) -> None:
        self.killed = True

    def wait(self, timeout=None):
        return 0


def _popen(clk, life, rate):
    def make(argv, stdout, stderr, env):
        return FakeProc(clk, life, rate, stdout)
    return make


def test_a_long_run_that_keeps_printing_is_never_stopped() -> None:
    clk = Clock()
    r = pg.run_guarded(["t"], 60, clock=clk.now, sleep=clk.sleep, popen=_popen(clk, 5000, 10),
                       cpu_probe=lambda pid: None, say=lambda m: None)
    assert r.returncode == 0 and clk.t >= 5000          # ran 83 min against a 60 s quiet period


def test_a_long_run_burning_cpu_without_output_is_never_stopped() -> None:
    clk = Clock()
    r = pg.run_guarded(["t"], 60, clock=clk.now, sleep=clk.sleep, popen=_popen(clk, 3000, 0),
                       cpu_probe=lambda pid: clk.t * 0.9, say=lambda m: None)
    assert r.returncode == 0 and clk.t >= 3000


def test_a_silent_idle_run_is_stopped_after_the_quiet_period_and_killed() -> None:
    clk, made = Clock(), []
    def popen(argv, stdout, stderr, env):
        made.append(FakeProc(clk, 10**9, 0, stdout))
        return made[0]
    with pytest.raises(subprocess.TimeoutExpired):
        pg.run_guarded(["t"], 60, clock=clk.now, sleep=clk.sleep, popen=popen, cpu_probe=lambda pid: 5.0,
                       say=lambda m: None)
    assert made[0].killed and 60 <= clk.t < 75


def test_cpu_jitter_below_the_floor_is_not_progress() -> None:
    clk = Clock()
    with pytest.raises(subprocess.TimeoutExpired):
        # 0.4% of a core: a guard that reset on this would never fire (livelock)
        pg.run_guarded(["t"], 60, clock=clk.now, sleep=clk.sleep, popen=_popen(clk, 10**9, 0),
                       cpu_probe=lambda pid: clk.t * 0.004, say=lambda m: None)
    assert clk.t < 100


def test_an_unreadable_cpu_is_never_progress() -> None:
    clk = Clock()
    with pytest.raises(subprocess.TimeoutExpired):
        pg.run_guarded(["t"], 60, clock=clk.now, sleep=clk.sleep, popen=_popen(clk, 10**9, 0),
                       cpu_probe=lambda pid: None, say=lambda m: None)


def test_a_note_goes_out_once_per_quiet_period_while_extending() -> None:
    clk, notes = Clock(), []
    pg.run_guarded(["t"], 60, clock=clk.now, sleep=clk.sleep, popen=_popen(clk, 400, 10),
                   cpu_probe=lambda pid: None, say=notes.append)
    assert 5 <= len(notes) <= 7 and all("still running" in n for n in notes)


def test_a_bad_quiet_period_is_refused() -> None:
    for bad in (0, -1, float("nan")):
        with pytest.raises(ValueError):
            pg.QuietGuard(bad)


def test_real_subprocess_keeps_output_and_exit_code_and_a_hung_one_is_killed() -> None:
    r = pg.run_guarded([sys.executable, "-c", "import sys;print('hi');print('err',file=sys.stderr);sys.exit(3)"],
                       30, text=True, poll_s=0.05, say=lambda m: None)
    assert (r.returncode, r.stdout.strip(), r.stderr.strip()) == (3, "hi", "err")
    with pytest.raises(subprocess.TimeoutExpired):
        pg.run_guarded([sys.executable, "-c", "import time;time.sleep(60)"], 1.5, poll_s=0.05, say=lambda m: None)


def test_tree_cpu_reads_this_process_on_linux() -> None:
    if not sys.platform.startswith("linux"):
        pytest.skip("linux /proc fallback")
    import os
    assert pg.tree_cpu_seconds(os.getpid(), psutil_mod=None) is not None or pg._import_psutil() is not None


def test_the_three_dev_tools_no_longer_use_a_wall_clock_timeout() -> None:
    for rel in ("compare_tesseract.py", "locks/candidates/resolve_torch_candidates.py"):
        text = (NESTEGG / rel).read_text(encoding="utf-8")
        assert "timeout=RUN_GUARD_S" not in text and "timeout=900" not in text, rel
        assert "run_guarded" in text, rel
    sc = (NESTEGG / "shortcut_start_check.py").read_text(encoding="utf-8")
    assert "clock() - t0 >= wait_s" not in sc and "QuietGuard" in sc


def test_workbench_harness_probes_use_the_quiet_period_not_a_wall_clock() -> None:
    text = (NESTEGG / "workbench_harness.py").read_text(encoding="utf-8")
    assert "timeout=300" not in text and "timeout=600" not in text
    assert text.count("run_guarded(") == 2


def _gone(pid: int) -> bool:
    import time

    import psutil

    for _ in range(50):
        if not psutil.pid_exists(pid) or psutil.Process(pid).status() == psutil.STATUS_ZOMBIE:
            return True
        time.sleep(0.1)
    return False


def test_a_hung_process_with_a_child_has_both_killed_by_the_guard(tmp_path: Path) -> None:
    """Real processes: the hung parent starts a child (and a grandchild) that would outlive it; all are dead after the stop."""
    pytest.importorskip("psutil")
    pidfile = tmp_path / "pids.txt"
    child = (
        "import subprocess, sys, time\n"
        "g = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(120)'])\n"
        f"open({str(tmp_path / 'g.txt')!r}, 'w').write(str(g.pid))\n"
        "time.sleep(120)\n"
    )
    parent = (
        "import subprocess, sys, time\n"
        f"c = subprocess.Popen([sys.executable, '-c', {child!r}])\n"
        f"open({str(pidfile)!r}, 'w').write(str(c.pid))\n"
        "time.sleep(120)\n"
    )
    with pytest.raises(subprocess.TimeoutExpired):
        pg.run_guarded([sys.executable, "-c", parent], 3, poll_s=0.05, say=lambda m: None)
    child_pid = int(pidfile.read_text())
    grandchild_pid = int((tmp_path / "g.txt").read_text())
    assert _gone(child_pid), "the hung process's child survived the guard"
    assert _gone(grandchild_pid), "the hung process's grandchild survived the guard"


def test_tree_cpu_counts_the_children_not_only_the_root() -> None:
    """The root sleeps while its child burns CPU: the tree reading must include the child (else a busy child looks hung)."""
    psutil = pytest.importorskip("psutil")
    import time

    child = "import time; t=time.time()\nwhile time.time()-t < 60: sum(range(10000))"
    root = subprocess.Popen([sys.executable, "-c",
                             f"import subprocess, sys, time; subprocess.Popen([sys.executable, '-c', {child!r}]); time.sleep(60)"])
    try:
        time.sleep(2.0)
        root_only = sum(psutil.Process(root.pid).cpu_times()[:2])
        tree = pg.tree_cpu_seconds(root.pid)
        assert tree is not None and tree > root_only + 0.5, (tree, root_only)
    finally:
        pg._kill_tree(root)
        root.wait(timeout=30)
