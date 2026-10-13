# Usage

Start here: `docs/project-plan.md`. Phase 0 validation is done: `docs/phase-0-kernel-validation.md`. Stay on **script tools**. Do not start Phase 1 UI. Do not switch the kernel.

## Script harness (current work)

`scripts/phase0/harness.py`

Pins `usd-brep==1.0.0` (`requirements.txt`). After every destructive call: manifold + volume asserts. `copy()` before booleans. Product APIs refuse mirror-union, oblique `linear_sweep`, cross-brep fillet, and `remove_fillet`.

```text
python3.12 -m pip install -r requirements.txt
python3.12 scripts/phase0/harness.py
```

`--refusals-only` checks the refused product APIs without the kernel.

## Complete product plan

`docs/project-plan.md`

usd-brep as kernel; Fusion Design modeling only. First product = unconstrained single-part solids. Phases 0–5. Phase 5 joints = UsdPhysics + Pinocchio FK (not PhysX / contact / FEA).

## Fusion 360 modeling scope (detail)

`docs/fusion-modeling-scope.md`

## Fusion 360 feasibility plan (kernel research)

`docs/fusion360-feasibility-plan.md`

## Phase 0 kernel validation (done)

`docs/phase-0-kernel-validation.md`

Known defects reproduced. Phase 1 MVP is not open.
