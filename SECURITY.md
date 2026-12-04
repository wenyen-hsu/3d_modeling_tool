# Security

## Reporting a vulnerability

Report vulnerabilities privately with GitHub private vulnerability reporting:

https://github.com/wenyen-hsu/3d_modeling_tool/security/advisories/new

Use that form. Do not open a public issue, pull request, or commit for an unfixed vulnerability.

The repository owner has to turn on private vulnerability reporting (Settings → Advanced Security → Private vulnerability reporting) before that page accepts reports. This document does not change repository settings. If the page is unavailable, contact the owner through a private GitHub channel they already use, and still do not file a public issue.

## Scope

In scope:

- The modeling scripts on `main`: `scripts/phase0` through `scripts/phase5`, including `safe.py`, the local viewer, sketch, history, joints, and STEP, STL, and USD export.
- Secrets or personal data committed to this repository.

Out of scope:

- There is no hosted service in this repository.
- Defects in upstream `usd-brep`, Pinocchio, `usd-core`, or Open CASCADE belong with those projects. `docs/phase-0-kernel-validation.md` already records known usd-brep silent failures. This tree routes around them in `safe.py` instead of calling the broken APIs.
- Contact, PhysX, FEA, sheet metal, CAM, drawings, and Fusion `.f3d` are not implemented. A missing feature there is not a vulnerability.

## Supported versions

There are no release tags yet. The supported line is the current `main` branch (design-modeling v3).
