"""Run a part's own model script with huggingface_hub's first-use symlink check made safe for parallel downloads.

A standard Windows account without Developer Mode cannot create symlinks (WinError 1314). huggingface_hub copes by
testing once per cache folder and writing plain files instead, but 0.36.2 records "supported" BEFORE it runs that
test, so the other download threads of snapshot_download read "supported" and call os.symlink. Holding a lock around
the check makes them wait for the real answer. No Windows setting is changed, and where symlinks work they are still
used.

  python hf_spoke_run.py <script.py> [args...]      (run with the part's own interpreter, cwd as for the script)
"""

from __future__ import annotations

import runpy
import sys
import threading
from pathlib import Path


def serialise_symlink_check(file_download=None) -> bool:
    """Wrap huggingface_hub.file_download.are_symlinks_supported in a lock. False (said) when huggingface_hub is not
    importable; SystemExit(1) when it is there but has no such function (the pinned version changed)."""
    if file_download is None:
        try:
            from huggingface_hub import file_download
        except ImportError as exc:
            print(f"INFO: huggingface_hub not wrapped ({exc})", flush=True)
            return False
    original = getattr(file_download, "are_symlinks_supported", None)
    if original is None:
        print("FAIL: huggingface_hub has no are_symlinks_supported; the symlink lock cannot be applied", flush=True)
        raise SystemExit(1)
    if getattr(original, "adastra_locked", False):
        return True
    lock = threading.Lock()

    def locked(*args, **kwargs):
        with lock:
            return original(*args, **kwargs)

    locked.adastra_locked = True
    file_download.are_symlinks_supported = locked
    return True


def main(argv: list[str]) -> None:
    serialise_symlink_check()
    script = Path(argv[0]).resolve()
    sys.argv = list(argv)
    sys.path[0] = str(script.parent)  # as `python <script>` would
    runpy.run_path(str(script), run_name="__main__")


if __name__ == "__main__":
    main(sys.argv[1:])
