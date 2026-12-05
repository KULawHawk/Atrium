# Candidate lists (not in use)

Decision 262 A (Jake, 11:42 AM CT 11/30/2026): native builds on both the PC (Windows x86) and the Dell (Linux ARM),
with one torch. The installer reads only `../lists/`; nothing in this folder is installed.

## torch215/ (19 lists)
Each list in `../lists/` that pins torch 2.6.0 (the 13 GPU readers, lens_roster, the two test environments,
apexbridge, harness_adapters, launcher and sequoia_bridge), re-resolved with **torch 2.15.0** (and **torchvision 0.29.2**
where the old list had torchvision) by `resolve_torch_candidates.py`.
- Every other pin is kept exactly. The one other change is **sympy 1.13.1 -> 1.14.0** (torch 2.15.0 needs it; the
  script loosens a pin only when uv reports a conflict on one of torch's own dependencies). The CUDA 12 pieces of
  torch 2.6.0 (`nvidia-*-cu12`, `triton 3.2.0`) are replaced by torch 2.15.0's CUDA 13 pieces, the same set that the
  in-use `_marker_cli` and `_mineru_cli` lists already pin.
- Linux aarch64 (the Dell) resolves to the **same set** for all 19. Windows resolves to the same set without the
  Linux-only CUDA names; the few Windows-only extras it reports (`colorama`, `pywin32`, `pyreadline3`,
  `pywin32-ctypes`) are the same for the in-use 2.6.0 lists. Details: `torch215_resolve_report.json`.
- Hashes: every file is already in `../SHA256SUMS_linux_x86_64.txt` and `../SHA256SUMS_win_amd64.txt`, and in
  `../SHA256SUMS_linux_aarch64.txt`, so the saved-copy build saves them for all three machines.

**When a candidate becomes the list in use (SET-11):** only after that part passes its comparison on the certified
sheets with the candidate. Then the candidate replaces `../lists/<same name>` in its own change, `LIST_STATUS.txt`
says what it was measured against, and the torch 2.6.0 list stays in git history and its files stay in the saved
copies (SET-10; nothing is deleted).

## Not here: HtrLens
HtrLens stays on torch 2.4.1 (`../lists/HtrLens_py3.12.txt`): kraken 5.3.0 needs torch ~=2.4 and Python below 3.13,
and coremltools (which kraken uses to load its model) has never shipped a Linux ARM build (PyPI, all 56 releases,
checked 11/30). On the platform matrix HtrLens is **x86-only**: it runs on the PC or a pod. kraken 7.2 (newest on
PyPI, checked 12:10 PM CT 11/30) does not change this: it needs coremltools ~=9.0 (no ARM build either) and torch
>=2.9.0,<=2.14, so it fits neither torch 2.15.0 nor the Dell.
