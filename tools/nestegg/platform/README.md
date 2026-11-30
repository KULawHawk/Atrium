# Platform kit (Decision 262 A)
`harvest_hashes.py` writes `SHA256SUMS_<platform>.txt` for every exact pin in a folder of lists, from PyPI's own
file hashes, choosing the file pip itself would choose (newest compatible glibc tag, the closest Python tag; a
Python 2 only file is never taken). A pin with no file is a named GAP, never skipped. Read-only: it reads PyPI's JSON
index and downloads no package.

Checked 11/30 against the committed files: run on `../locks/lists`, it reproduces `SHA256SUMS_linux_x86_64.txt` and
`SHA256SUMS_win_amd64.txt` line for line for every pin in use (0 differences). `../locks/SHA256SUMS_linux_aarch64.txt`
was made with it from `../locks/lists` and `../locks/candidates/torch215` (402 wheel lines; GPUtil, coremltools and
langdetect are source-only and already in `SHA256SUMS_sdist.txt`).

    python -I harvest_hashes.py --lists ../locks/lists --platform linux_aarch64 --glibc 2.39 --out <dir>
    python -I harvest_hashes.py --lists ../locks/candidates/torch215 --platform linux_aarch64 --skip '' --out <dir>

On linux_aarch64, the plain torch 2.6.0 / torchvision 0.21.0 pins resolve to PyPI's ARM files, which are the **CPU**
builds; their CUDA 12 pieces have no ARM file and are left to the torch row. The `+cu124` pins (and HtrLens's torch
2.4.1) are not on PyPI and are left out on purpose, the same as the reviewed kit v0.2: HtrLens is x86-only. Compared
with kit v0.2's file (384 lines): the same pins, plus the 18 CUDA 13 files of the torch 2.15.0 candidates; 12 files
differ only in which of a version's files is taken (pip's own choice here, which matches the x86 file), and the two
kit v0.2 picks pip refuses or would not take on Python 3.13 (langdetect's Python 2 file, multiprocess's py310 file)
are replaced by langdetect's source file and multiprocess's py313 file. GPU work on the Dell needs
the torch 2.15.0 candidates. The installer reads the aarch64 file on Linux ARM (Atrium #126); a list measured only
on x86 HOLDs there and never passes as measured. The saved-copy build reads it too, so the ARM files are saved.
