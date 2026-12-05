# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

First changelog entry. It records the design-modeling v3 state already on `main` (tested 2026-11-24). It does not add modeling features.

### Added

- Script solids through `scripts/phase0/safe.py`, on pinned `usd-brep` 1.0.0, with OCCT when that kernel cannot do the operation. Covered operations include primitives, extrude, revolve, sweep presets, loft, booleans, mirror, fillet, chamfer, shell, planar cut, move, press/pull, hole, rectangular and circular patterns, and STEP/STL round-trip.
- Browser viewer in `scripts/phase1/viewer.py`: sketch and 2D constraints, timeline replay, document parameters, work planes, axes, and points, and open-chain joints (UsdPhysics prims, Pinocchio forward kinematics).
- Checks: `scripts/phase0/harness.py` and `scripts/phase1/viewer.py --check`.
- Hands-on notes and stills in `docs/v3-test-report.md` and `media/v3-test/`.

### Not in this tree

Contact, PhysX, FEA, sheet metal, CAM, drawings, and Fusion `.f3d`. See `docs/next-plan.md`.
