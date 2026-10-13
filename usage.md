# Usage

Start here: `docs/project-plan.md`. Phase 0 is done (`docs/phase-0-kernel-validation.md`). Script wrappers now make four basics pass; see `docs/next-plan.md`. **No Phase 1 UI. Do not switch the kernel.**

## Next plan (current)

`docs/next-plan.md`

Traditional Chinese. Fusion Design comparison table. What wrappers unlocked vs still no-UI.

## Safe script API

`scripts/phase0/safe.py` — `symmetric_union`, `extrude`, `fillet_own_edges`, `replay_unfillet`

`scripts/phase0/harness.py` — default run is the four user-facing ops (must pass). `--kernel-bugs` reproduces raw usd-brep defects. `--refusals-only` needs no kernel.

```text
python3.12 -m pip install -r requirements.txt
python3.12 scripts/phase0/harness.py
```

Pins `usd-brep==1.0.0` when that wheel exists. Broken ops (or no wheel) use OCCT/OCP, then convert back if usd-brep can read `.brep`. Manifold + volume after every destructive call. `copy()` before booleans. Raw scale-mirror union, public oblique `linear_sweep`, cross-brep fillet, and `remove_fillet` stay refused.

## Complete product plan

`docs/project-plan.md`

## Scope / feasibility / Phase 0

`docs/fusion-modeling-scope.md`  
`docs/fusion360-feasibility-plan.md`  
`docs/phase-0-kernel-validation.md`
