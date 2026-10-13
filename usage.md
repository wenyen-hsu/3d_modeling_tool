# Usage

Start here: `docs/project-plan.md`. Phase 0 is done. Phase 1 **script** basics are wrapped and tested. Phase 1 MVP viewport is open and may **only** call `scripts/phase0/safe.py`. **Do not switch the kernel.**

## Safe script API

`scripts/phase0/safe.py`

Tested: primitives, extrude (incl. oblique), revolve, general boolean, symmetric union, true Mirror (arbitrary plane via OCCT), own-body fillet, remove recognized constant-radius fillets (OCCT defeaturing; raw `remove_fillet` still refused), fillet-remove via copy, shell both directions, planar cut, translate, tessellate (faces + B-Rep edges).

```text
python3 scripts/phase0/harness.py
```

`--kernel-bugs` reproduces raw usd-brep defects (needs the 1.0.0 wheel). `--refusals-only` needs no kernel.

Pins `usd-brep==1.0.0` when that wheel exists. Broken ops (or no wheel) use OCCT/OCP. Manifold + volume after every destructive call. `copy()` before booleans.

## Viewport

`scripts/phase1/viewer.py` — single-part viewer (shaded faces + B-Rep edges). Buttons: box, extrude, boolean, fillet, mirror, shell. No sketch solver, timeline, joints, or remove-fillet control. Every solid is built through `safe.py`.

```text
python3 scripts/phase1/viewer.py
```

Opens http://127.0.0.1:8765/ (`--host` / `--port` / `--no-open`). `--check` tessellates every demo and exits.

UI gate: wrapped API only + `harness.py` green.

## Plans

`docs/project-plan.md`  
`docs/next-plan.md`  
`docs/fusion-modeling-scope.md`  
`docs/fusion360-feasibility-plan.md`  
`docs/phase-0-kernel-validation.md`
