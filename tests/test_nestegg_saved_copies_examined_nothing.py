"""saved_copies check / pull: an index that lists nothing, or a --only that names nothing listed, is a FAIL, never PASS 0."""

from __future__ import annotations

import json
from pathlib import Path

from test_nestegg_saved_copies import _pull_setup, sc


def test_check_of_a_folder_whose_index_lists_nothing_is_a_fail(tmp_path: Path) -> None:
    (tmp_path / sc.INDEX).write_text("{}", encoding="utf-8")
    out: list[str] = []
    assert sc.check_folder(tmp_path, say=out.append) == 1
    assert out and out[-1].startswith("SAVED-COPIES: FAIL") and not any("PASS" in o for o in out)


def test_pull_of_releases_that_list_nothing_is_a_fail(tmp_path: Path, monkeypatch, capsys) -> None:
    cfg, entry, sha = _pull_setup(tmp_path, monkeypatch, {"packages-v1": True, "programs-v1": True},
                                  {"packages-v1": True, "programs-v1": True})
    entry.clear()  # both releases publish an empty INDEX.json
    assert sc.pull(tmp_path / "home", cfg) == 1
    assert "SAVED-COPIES: FAIL" in capsys.readouterr().out


def test_pull_only_naming_a_file_no_release_lists_is_a_fail(tmp_path: Path, monkeypatch, capsys) -> None:
    cfg, entry, sha = _pull_setup(tmp_path, monkeypatch, {"packages-v1": True, "programs-v1": False}, {"packages-v1": True})
    assert sc.pull(tmp_path / "home", cfg, {"0" * 64}) == 1
    out = capsys.readouterr().out
    assert "SAVED-COPIES: FAIL" in out and "PASS" not in out
    assert sc.pull(tmp_path / "home", cfg, {sha}) == 0  # the real one still pulls
