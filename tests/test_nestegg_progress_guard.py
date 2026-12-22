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
