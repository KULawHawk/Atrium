"""No key-named variable reaches a child process the installer starts directly (follow-up to Atrium #196, R3j 12/22).

#196 covered pytest_env and run() only. These tests plant DUMMY MARKER variables (never a real key: the value is the
literal text below) and look at the environment each direct child is given: the ``-I -c`` probes, the Workbench
start-up, PowerShell, the shortcut launch (its own test file), git, gh and the HtrLens load check.
"""

from __future__ import annotations

import ast
import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

NESTEGG = Path(__file__).resolve().parents[1] / "tools" / "nestegg"
MARK = "DUMMY-MARKER-NOT-A-KEY"
SWITCH = "HF_HUB_DISABLE_IMPLICIT_TOKEN"
# key-named: stripped by NAME everywhere
KEYS = ("ANTHROPIC_API_KEY", "HF_TOKEN", "HUGGING_FACE_HUB_TOKEN", "RUNPOD_API_KEY", "CONCLAVE_VAULT_KEY",
        "CONCLAVE_LOCUTUS_KEY_FILE", "MY_DB_PASSWORD", "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN", "NTFY_AUTH",
        "ADASTRA_SECRET", "HF_HUB_DISABLE_IMPLICIT_TOKEN_EXTRA", "XHF_HUB_DISABLE_IMPLICIT_TOKEN")
GH = ("GH_TOKEN", "GITHUB_TOKEN")              # the GitHub CLI's own names: only a GitHub child may see them
# not key-named, but nothing a child needs: an index URL can carry a password, the others change what code is loaded
UNLISTED = ("PIP_INDEX_URL", "PIP_EXTRA_INDEX_URL", "PYTHONPATH", "PYTHONSTARTUP", "GIT_ASKPASS", "UNLISTED_ORDINARY")
PROXY = ("HTTPS_PROXY",)


def _load(name: str, tag: str = "ce"):
    spec = importlib.util.spec_from_file_location(f"nestegg_{name}_{tag}", NESTEGG / f"{name}.py")
    m = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = m
    spec.loader.exec_module(m)
    return m


@pytest.fixture()
def planted(monkeypatch):
    for k in KEYS + GH + UNLISTED + PROXY + (SWITCH,):
        monkeypatch.setenv(k, MARK)
    monkeypatch.setenv("ADASTRA_ORDINARY", "kept")
    return monkeypatch


def marked(env) -> set[str]:
    """The NAMES in a child's environment that still hold the dummy marker. None means the child inherits everything."""
    assert env is not None, "no env= was given: the child inherits this process's whole environment"
    return {k for k, v in env.items() if v == MARK}


class Spy:
    """Stands in for subprocess.run / subprocess.Popen and keeps the env= each child was given."""

    def __init__(self, stdout: str = "", rc: int = 0) -> None:
        self.envs: list = []
        self.cmds: list = []
        self.stdout, self.rc = stdout, rc

    def run(self, cmd, **kw):
        self.cmds.append(list(map(str, cmd)))
        self.envs.append(kw.get("env"))
        out = self.stdout if kw.get("text") or kw.get("universal_newlines") else self.stdout.encode()
        return subprocess.CompletedProcess(cmd, self.rc, stdout=out, stderr=out[:0])


# ---- the rule itself -------------------------------------------------------------------------------------------------

def test_the_safety_switch_is_exempt_by_exact_name_only() -> None:
    ce = _load("child_env")
    env = {SWITCH: "1", SWITCH + "_EXTRA": "x", "X" + SWITCH: "x", "HF_TOKEN": "x", "PATH": "p", SWITCH.lower() + "s": "x"}
    assert ce.strip_key_vars(env) == {SWITCH: "1", "PATH": "p"}      # R3b: the switch must survive the key-name rule
    assert not ce.is_key_named(SWITCH) and ce.is_key_named("HF_TOKEN") and ce.is_key_named(SWITCH + "_2")
    ip = _load("install_parts")
    assert ip.strip_key_vars(env) == {SWITCH: "1", "PATH": "p"} and ip.KEY_LIKE is ce.KEY_LIKE   # one rule, not two


def test_every_built_environment_sets_the_switch_itself(planted) -> None:
    """The inherited value under the exempt name is never passed on (nothing can ride through under that name)."""
    ce, ip = _load("child_env"), _load("install_parts")
    for tier in ce.TIERS:
        assert ce.child_env(tier)[SWITCH] == "1"
    assert ip.pytest_env()[SWITCH] == "1"
    assert ce.no_implicit_token({SWITCH: MARK, "A": "b"}) == {SWITCH: "1", "A": "b"}


def test_tiers_are_an_allow_list_and_only_the_github_tier_sees_github_names(planted) -> None:
    ce = _load("child_env")
    local, net, gh = (ce.child_env(t) for t in ce.TIERS)
    assert marked(local) == set()                                   # no key, no index URL, no proxy, nothing unlisted
    assert marked(net) == set(PROXY)
    assert marked(gh) == set(PROXY) | set(GH)                       # and still no other key-named variable
    for env in (local, net, gh):
        assert env["ADASTRA_ORDINARY"] == "kept" and "PATH" in env
    assert set(ce.dropped_names("local")) >= set(KEYS) | set(GH) | set(UNLISTED)
    with pytest.raises(ValueError):
        ce.child_env("everything")


def test_extra_is_the_callers_own_and_a_key_named_also_is_refused(planted) -> None:
    ce = _load("child_env")
    env = ce.child_env("local", {"CONCLAVE_LOCUTUS_KEY_FILE": "/a/path"}, also={"UNLISTED_ORDINARY", "HF_TOKEN"})
    assert env["CONCLAVE_LOCUTUS_KEY_FILE"] == "/a/path"            # a path the caller names in code, not the inherited value
    assert marked(env) == {"UNLISTED_ORDINARY"}                     # 'also' admits an ordinary name, never a key-named one


def test_the_allow_list_admits_every_name_the_installer_itself_reads() -> None:
    """A child must see the same model-folder and cache settings the installer reads, or the two look in different
    places (the IN-11 v6j false OK). Every literal name read from the environment, and every name the model manifest
    gives, is either admitted or is a key-FILE name the caller passes on purpose."""
    ce, ip = _load("child_env"), _load("install_parts")
    read: set[str] = set()
    for f in ("install_parts", "install_finish", "shortcut_start_check", "fetch_code", "saved_copies", "htrlens_models"):
        tree = ast.parse((NESTEGG / f"{f}.py").read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            src = ast.unparse(node) if isinstance(node, (ast.Call, ast.Subscript)) else ""
            if src.startswith(("os.environ.get(", "os.environ[", "os.getenv(", "env.get(")):
                arg = node.args[0] if isinstance(node, ast.Call) and node.args else getattr(node, "slice", None)
                if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                    read.add(arg.value)
    read |= {ip.MINERU_MODELS_ENV, ip.MINERU_CONFIG_ENV}
    manifest = ip.manifest_env_names()
    assert {"HF_HUB_CACHE", "HF_HOME", "XDG_CACHE_HOME", "ADASTRA_PWSH", "ADASTRA_INSTALL_ROOT"} <= read and manifest
    assert all(not ce.is_key_named(n) for n in manifest), "a model manifest names a key-looking variable"
    # PYTHONPATH is dropped on purpose: pytest_env builds it for a part's tests only, and every direct child runs with -I
    refused = sorted(n for n in (read | manifest) - {"PYTHONPATH"} if not ce.allowed(n, "local", manifest))
    assert refused == [], f"read by the installer but dropped from its children: {refused}"


# ---- every direct child ----------------------------------------------------------------------------------------------

def test_install_parts_probes_get_no_key_named_variable(planted, tmp_path) -> None:
    ip = _load("install_parts")
    spy = Spy(stdout="(3, 13)\n")
    planted.setattr(ip.subprocess, "run", spy.run)
    planted.setattr(ip.shutil, "which", lambda name: "/fake/" + name)
    ip.base_python("3.13")
    ip.has_nvidia()
    assert len(spy.envs) == 2
    for env in spy.envs:
        assert marked(env) == set() and env[SWITCH] == "1" and env["ADASTRA_ORDINARY"] == "kept"


def test_a_manifest_named_model_folder_variable_still_reaches_a_probe(planted, tmp_path) -> None:
    ip = _load("install_parts")
    here = tmp_path / "nestegg"
    here.mkdir()
    (here / "models_pinned.json").write_text(json.dumps({"readers": {"R": {"models": {"m": {
        "local_dir": {"env": "UNLISTED_ORDINARY", "default": "~/x"}}, "k": {"local_dir": {"env": "HF_TOKEN"}}}}}}), encoding="utf-8")
    planted.setattr(ip, "HERE", here)
    assert ip.manifest_env_names() == {"UNLISTED_ORDINARY", "HF_TOKEN"}
    assert marked(ip.local_env()) == {"UNLISTED_ORDINARY"}          # the manifest cannot open the door for a key name


def test_no_direct_child_in_the_installer_is_started_without_an_environment_of_its_own() -> None:
    """Source lock: every subprocess call in the files that run during an install names env=, and never hands on
    os.environ unless it goes through the key-name strip. (workbench_harness.py is itself started with the allow-list
    environment, so its own children inherit a clean one; the dev-only tools are listed in the audit report.)"""
    problems = []
    for f in ("install_parts", "install_finish", "shortcut_start_check", "fetch_code", "saved_copies", "htrlens_models"):
        tree = ast.parse((NESTEGG / f"{f}.py").read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not (isinstance(node, ast.Call) and ast.unparse(node.func) in
                    ("subprocess.run", "subprocess.Popen", "subprocess.check_output", "subprocess.call", "subprocess.check_call")):
                continue
            env = next((ast.unparse(k.value) for k in node.keywords if k.arg == "env"), None)
            if env is None:
                problems.append(f"{f}.py:{node.lineno} no env=")
            elif "os.environ" in env and "strip_key_vars(" not in env:
                problems.append(f"{f}.py:{node.lineno} env={env}")
    assert problems == []
    for f in ("install_finish", "shortcut_start_check", "fetch_code", "saved_copies", "htrlens_models"):
        assert "dict(os.environ" not in (NESTEGG / f"{f}.py").read_text(encoding="utf-8"), f


@pytest.mark.skipif(os.name == "nt", reason="the fake environment python is a POSIX shell script")
def test_workbench_startup_and_switch_query_children_see_no_key_named_variable(planted, tmp_path) -> None:
    """Real children: a fake workbench python writes the NAMES holding the dummy marker to a file."""
    fin = _load("install_finish")
    lay = fin.Layout(tmp_path / "AdAstra")
    py = lay.env_py("workbench")
    py.parent.mkdir(parents=True)
    seen = tmp_path / "seen"
    seen.mkdir()
    py.write_text("#!/bin/sh\n"
                  f'env | grep "={MARK}$" | cut -d= -f1 > "$ADASTRA_TEST_SEEN/$$.names"\n'
                  f'echo "$HF_HUB_DISABLE_IMPLICIT_TOKEN" > "$ADASTRA_TEST_SEEN/$$.switch"\n'
                  'echo \'{"keys": {"A": "readers_on.a"}, "path": "/nowhere/user_settings.json"}\'\n'
                  "exit 0\n", encoding="utf-8")
    py.chmod(0o755)
    planted.setenv("ADASTRA_TEST_SEEN", str(seen))
    ans, problem = fin.switch_names(lay)
    assert problem is None and ans["keys"] == {"A": "readers_on.a"}
    rep = fin.Report()
    fin.core_startup(rep, lay, False, timeout=30)
    assert rep.fails == 0
    names = sorted(seen.glob("*.names"))
    assert len(names) == 2                                           # the switch query and the start-up both ran
    for f in names:
        assert f.read_text(encoding="utf-8").split() == [], f"key-named or unlisted variables reached the child: {f.read_text()}"
    assert {f.read_text(encoding="utf-8").strip() for f in seen.glob("*.switch")} == {"1"}


def test_powershell_child_gets_the_allow_list_plus_its_own_values(planted) -> None:
    fin = _load("install_finish")
    spy = Spy()
    planted.setattr(fin.subprocess, "run", spy.run)
    planted.setattr(fin, "pwsh_problem", lambda exe: None)
    fin.WindowsShell()._ps("exit 0", {"ADASTRA_LNK": "C:\\x.lnk"})
    (env,) = spy.envs
    assert marked(env) == set() and env["ADASTRA_LNK"] == "C:\\x.lnk" and env[SWITCH] == "1"


def test_git_gets_github_names_only_when_it_talks_to_github(planted, tmp_path) -> None:
    fc = _load("fetch_code")
    spy = Spy()
    planted.setattr(fc.subprocess, "run", spy.run)
    fc.git(["rev-parse", "HEAD"], cwd=tmp_path)                                   # local
    fc.git(["clone", "--quiet", str(tmp_path / "a.bundle"), str(tmp_path / "b")])  # a clone from a local bundle: local
    fc.git(["fetch", "--quiet", "origin", "0" * 40], cwd=tmp_path, extra_c=["credential.helper=", fc.GH_CRED])
    local1, local2, github = spy.envs
    assert marked(local1) == set() and marked(local2) == set()
    assert marked(github) == set(GH) | set(PROXY)                                 # gh's own names and the proxy, no other key
    for env in spy.envs:
        assert env["GIT_TERMINAL_PROMPT"] == "0"


@pytest.mark.parametrize("standalone", [False, True])
def test_gh_children_get_github_names_and_no_other_key(planted, tmp_path, standalone) -> None:
    """Also for the copy of saved_copies.py that runs without its neighbours (the adastra-saved-copies repo)."""
    if standalone:
        import shutil
        (tmp_path / "nestegg").mkdir()
        shutil.copy(NESTEGG / "saved_copies.py", tmp_path / "nestegg" / "saved_copies.py")
        spec = importlib.util.spec_from_file_location("nestegg_saved_copies_alone", tmp_path / "nestegg" / "saved_copies.py")
        sc = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(sc)
    else:
        sc = _load("saved_copies")
    spy = Spy()
    planted.setattr(sc.subprocess, "run", spy.run)
    planted.setattr(sc.shutil, "which", lambda name: "/fake/gh")
    assert sc._gh_ok() is True
    sc._release_exists("o/r", "t")
    sc._release_get("o/r", "t", tmp_path)("nothing.bin")
    assert len(spy.envs) == 3
    for env in spy.envs:
        assert marked(env) == set(GH) | set(PROXY) and "PATH" in env
    src = (NESTEGG / "saved_copies.py").read_text(encoding="utf-8")
    assert src.count("env=gh_env()") == 4                            # auth status, two downloads, release view


def test_htrlens_load_check_child_is_offline_and_sees_no_key_named_variable(planted) -> None:
    hm = _load("htrlens_models")
    spy = Spy()
    planted.setattr(subprocess, "run", spy.run)

    class Rep:
        def row(self, *a) -> None:
            pass
    hm.load_check(Rep(), "both")
    (env,) = spy.envs
    assert marked(env) == set() and env["HF_HUB_OFFLINE"] == "1" and env["TRANSFORMERS_OFFLINE"] == "1" and env[SWITCH] == "1"


def test_run_children_keep_the_switch_and_lose_key_names(planted, tmp_path) -> None:
    """pip, a part's tests and the model downloads (run()): key names stripped as in #196, and the switch now set."""
    ip = _load("install_parts")
    log = tmp_path / "log.txt"
    code = f"import os; print(sorted(k for k, v in os.environ.items() if v == {MARK!r})); print('switch', os.environ.get({SWITCH!r}))"
    assert ip.run([sys.executable, "-c", code], log) == 0
    out = log.read_text(encoding="utf-8")
    assert "switch 1" in out
    assert not any(k in out for k in KEYS + GH)


def test_a_lookalike_unicode_name_is_never_the_exempt_name(monkeypatch) -> None:
    """Both reviewers (R3b, R3j): str.upper() folds the dotless i onto I, so on Windows (names compared upper-case) a look-alike
    spelling of the switch must not become the exempt name. The name must be ASCII before it is upper-cased."""
    ce = _load("child_env")
    # a name whose .upper() equals the switch (the dotless i, U+0131, upper-cases to I):
    fake = "hf_hub_disable_impl\u0131cit_token"
    assert fake.upper() == SWITCH and not fake.isascii()                          # the trap is real
    for win in (False, True):
        monkeypatch.setattr(ce, "_WIN", win)
        assert ce.is_key_named(fake) and ce.strip_key_vars({fake: "1", "PATH": "p"}) == {"PATH": "p"}
        assert ce.no_implicit_token({fake: "x"}) == {fake: "x", SWITCH: "1"}       # not mistaken for the switch, not removed as it
    monkeypatch.setattr(ce, "_WIN", True)
    assert not ce.is_key_named(SWITCH.lower()) and ce.strip_key_vars({SWITCH.lower(): "1"}) == {SWITCH.lower(): "1"}  # ASCII still folds
