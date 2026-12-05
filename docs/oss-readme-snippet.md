# README draft

The public README is already on `main`. Do not paste this file over `README.md`.

## Vision

The goal of this project is to build open-source 3D modeling software that is easier for everyone to use. Anyone should be able to go from a 2D sketch and a timeline replay to STEP, STL, and USD export on their own machine, without a closed CAD account.

## Ecosystem impact

This repository is a local, readable solid modeler for people who do not want a closed CAD account. Geometry that usd-brep 1.0.0 can do stays on that kernel in `scripts/phase0/safe.py`. Operations it cannot do correctly go through OCCT (`import OCP`, package `cadquery-ocp`). The browser page in `scripts/phase1/viewer.py` builds solids only through that wrapper.

What that adds to the open modeling stack:

- A Python path from a 2D sketch and a timeline to a solid, on your own machine. The solver is `scripts/phase3/solver.py`. Replay is `scripts/phase2/history.py`.
- Files other tools already read. STEP and STL go through OCCT, with a volume round-trip in `safe.export_roundtrip`. The USD export writes UsdPhysics joints from `scripts/phase5/joints.py`. Motion is Pinocchio forward kinematics, not a physics engine.
- A stated boundary. Closed loops, contact, PhysX, FEA, sheet metal, CAM, drawings, and Fusion `.f3d` files are not in this tree (`docs/next-plan.md`).

The license chosen for reuse is Apache-2.0. The `LICENSE` file is already on `main`.

## CI badge

The badge stays empty until `.github/workflows/ci.yml` is on the default branch.

```markdown
[![CI](https://github.com/wenyen-hsu/formade/actions/workflows/ci.yml/badge.svg)](https://github.com/wenyen-hsu/formade/actions/workflows/ci.yml)
```
