# Design-modeling v3 — hands-on test report

**Date:** 2026-11-24 (Asia/Taipei)  
**Repo tip at test start:** [`b344593`](https://github.com/wenyen-hsu/3d_modeling_tool/commit/b344593105079ee4b81e5a40396454d33b9eeb6e) (Option F)  
**Fix commit:** [`3556a9c`](https://github.com/wenyen-hsu/3d_modeling_tool/commit/3556a9cf5cf1d9c9356550f8c7b55d3924116d0b) — `paintSelection` null-guard + status harden  
**Method:** live `python3 scripts/phase1/viewer.py --host 127.0.0.1 --port 8765` + HTTP API for every “What to test manually” step in the four v3 completion notes; Playwright (system Chrome) + chrome-devtools for browser UI screenshots.  
**Screenshots:** Project Agent Store `media/v3-test/` (also under repo `media/v3-test/`)  
**API log:** `media/v3-test/api-results.json`

## Summary

| Suite | Steps | Pass | Fail |
|---|---:|---:|---:|
| D — parameters | 5 | 5 | 0 |
| G — sketch edit | 6 | 6 | 0 |
| E — assembly | 6 | 6 | 0 |
| F — export | 6 | 6 | 0 |
| **Total (API)** | **23** | **23** | **0** |
| UI bug found | — | fixed | paintSelection crash on assembly meshes without vertex colors |

**Verdict:** v3 D/G/E/F manual checklist **PASS** on live viewer. One UI crash found during browser exercise and fixed (null-guard in `paintSelection` + safer status bar; Drive-stop badge).

---

## D — deeper parameters

| # | Step | Expected | Actual | Result |
|---|---|---|---|---|
| 1a | Add `d1=12`, `d2=d1/2`; box length=`d1` width=`d2` height=10 | vol ≈ 720 | vol=720.0 | PASS |
| 1b | Change `d1` → 14 | vol ≈ 980 | vol=980.0 | PASS |
| 2a | Fillet radius=`d2*0.2` | volume shrinks | vol=963.18 (<980) | PASS |
| 2b | Pattern `count_u=2+1` | vol ≈ 3000 | vol=3000.0 | PASS |
| 3 | Over-constrain sketch (extra distance `c_bad`) | overconstrained + conflict ids | status=overconstrained; conflicts include `c_bad` | PASS |

Screenshot: `media/v3-test/02-params-box.png`

---

## G — sketch edit

| # | Step | Expected | Actual | Result |
|---|---|---|---|---|
| 1a | Extend line to cutter | endpoint reaches x=6 | xs=[0.0, 6.0] | PASS |
| 1b | Trim line at cutter | span ≤ 4.2 | span=4.0 | PASS |
| 2 | Rect → Offset 2 → extrude | vol ≈ 336 | vol=336.0 | PASS |
| 3 | Unconstrained rect → sketch fillet → extrude | 10 < vol < 160.5 | vol=159.03 | PASS |
| 4 | Concentric + Equal + R=4 | centers coincide, r=4 | c0=c1=[1,0.5]; r≈4 | PASS |
| 5 | Half-profile + construction axis → Mirror → extrude | vol ≈ 80 | vol=80.0 | PASS |

Screenshot: `media/v3-test/03-sketch-offset-extrude.png`

---

## E — assembly deepen

| # | Step | Expected | Actual | Result |
|---|---|---|---|---|
| 1a | Joints→Multi | name=multi, ≥3 parts | 3 parts | PASS |
| 1b | Drive `hinge_a` past 60° | stops at upper limit | drive_stopped at=60.0 | PASS |
| 2 | Gears; set `shaft_a`=30° | `shaft_b`≈−60 (ratio −2) | a=30 b=-60 | PASS |
| 3a | Box → New Part | Part1 committed | components=[Part1] | PASS |
| 3b | Second box → assemble_components | ≥2 parts, ≥1 joint | 2 parts, 1 joint | PASS |
| 3c | Drive hinge to 40° within ±45 | target≈40, not stopped | target=40.0 | PASS |

Screenshots: `media/v3-test/04-multi-drive-limit.png`, `media/v3-test/05-gears-link.png`

---

## F — export

| # | Step | Expected | Actual | Result |
|---|---|---|---|---|
| 1a | Box → STEP (API export) | file + roundtrip_ok | path under `scripts/phase1/exports/`; Δ=0 | PASS |
| 1b | Re-import STEP via `safe.import_step` | volume matches | vol_back=1000 | PASS |
| 2a | Box → STL | file + roundtrip_ok | Δ=0 | PASS |
| 2b | Re-import STL via `safe.import_stl` | volume matches | vol_back=1000 | PASS |
| 3a | Revolute → USD | Physics*Joint in file | PhysicsRevoluteJoint present; Stage.Open OK | PASS |
| 3b | pxr type check | PhysicsRevoluteJoint prim | has_rev=True; prims /World/joints/hinge | PASS |

Screenshot: `media/v3-test/06-export-usd-status.png`  
Artifacts: `scripts/phase1/exports/v3-test-box.step`, `v3-test-box.stl`, `v3-test-revolute.usda`

---

## Bugs found & fixes

| Bug | Impact | Fix |
|---|---|---|
| `paintSelection` assumed `geometry.getAttribute("color")` always exists | Browser status showed `Cannot read properties of undefined (reading 'count')` after Box when session still held an assembly (no vertex colors on assembly part meshes) | Null-guard colors; harden status volume line; show Drive-stop badge |

Gates after fix: `harness.py` green, `viewer.py --check` green.
