# audit_crops (CR-21)

PC-side crop kits for the split-spot audit sheets. Moved here from the shared project folder so they have a repo home, PR review and CI.
No registry, contract or lock-list change; these files are tooling only and no APEX reader or score uses them.

- `stage2/crop_picked.py` (kit v5c): two strips of one item that overlap on the page are drawn as ONE picture, so no line or neighbour is shown twice (sheet 2 #34, BBHI2 p136). Strips that only touch stay two pictures. `--min-cropped N` sets the PASS floor for a small re-crop.
- `stage1/crop_picked.py` (kit v2): same `plan()` fix for stage 1.
- `census_stage1_overlap.py`: read-only census of how many stage 1 items change plan.
- `stage*/test_*.py`: kit tests, run by `tests/test_audit_crops.py` (the kit tests that render pages need PyMuPDF and print SKIPPED=n without it; a skip is not a pass).

Run one by hand: `python -I -B tools/audit_crops/stage2/test_cr21_overlap.py` (last line `TEST-CR21: PASS tests=15 failed=0 SKIPPED=0`).

Not moved: `recompose_overlap_cr21.py` (needs the build_stage2.py scratch builder, which is not on the share), the 94-item re-crop kit folder (data and wheelhouse) and the jobs files. The 94 re-crop still waits for 340/The Dude.
Origin: pc-items/split_stage2_crops_v5c_cr21_2026-12-17 and split_stage1_crops_v2_cr21_2026-12-17 (R3b CLEAR WITH NOTES 12/17).
