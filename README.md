# 3D Modeling Tool

[![License: Apache 2.0](https://img.shields.io/badge/License-Apache_2.0-blue.svg)](LICENSE)

A local open-source solid modeler for sketching a part, replaying a timeline, driving an open-chain assembly, and exporting STEP, STL, or USD, so more people can model without a closed CAD account.

Work in progress. The commands below are what `main` runs today. This repository does not call the Grok or xAI API.

## Mission

To build open-source 3D modeling software that is easier for everyone to use.

## How it was built

Built with Grok Build and Devin. Grok Build is the main partner on this project; Devin is the other.

Commits and pull requests do not contain the name "Grok Build". These are the records in the repository:

- Of the 26 commits on `main`, 25 list wenyen-hsu as the author. One is authored by Cursor Agent: [8a7c418](https://github.com/wenyen-hsu/3d_modeling_tool/commit/8a7c418ee81bb722a731b7d76476ac8faf6a864b) adds chamfer, Pin-Slot, and Planar joints, plus `docs/fusion-design-composition.md`. That commit is also `cursor/fusion-design-match-c7ab`.
- Other `cursor/*` branches point at commits that are already on `main` and list wenyen-hsu as the author. Example: [61ef925](https://github.com/wenyen-hsu/3d_modeling_tool/commit/61ef925cfd7a6e30ac4b687663d0f62277cd7c81) on `cursor/design-modeling-v1-7e84` (loft, hole, patterns, spline, ball joint).
- Devin AI authored the commits on `devin/*` (453 commits). Those commits are not on `main`. Example: [57460e9](https://github.com/wenyen-hsu/3d_modeling_tool/commit/57460e928966d3b98b94cb8fc41707496d562cf8) on `devin/1795190551-cad-workbench`. Open pull requests from those branches include [#1](https://github.com/wenyen-hsu/3d_modeling_tool/pull/1). [#6](https://github.com/wenyen-hsu/3d_modeling_tool/pull/6) and [#7](https://github.com/wenyen-hsu/3d_modeling_tool/pull/7) merged into `devin/1795193440-macos-integration`, not into `main`.
- The initial commit [119e0d9](https://github.com/wenyen-hsu/3d_modeling_tool/commit/119e0d9ccd755956bfb40a1c334d797067cf4b55) records Claude as a co-author. That is separate from Grok Build and Devin.

## Install

Python 3.12. These two commands were run on Python 3.12.3:

```bash
python3 -m pip install -r requirements.txt
python3 -m pip install 'cadquery-ocp==7.8.1.1.post1'
```

`requirements.txt` pins `usd-brep==1.0.0`, `pin==4.1.0`, and `usd-core==26.8`. Revolve, booleans, fillets, and STEP/STL export import `OCP`. That file does not pin it. `cadquery-ocp` is the binding used for the checks below.

## Quick start

```bash
python3 scripts/phase0/harness.py
python3 scripts/phase1/viewer.py --check
python3 scripts/phase1/viewer.py --host 127.0.0.1 --port 8765 --no-open
```

Open http://127.0.0.1:8765/. The first two commands are the checks. The third serves the page and does not open a browser. Stop it with Ctrl-C. `--host` and `--port` change the address. Drop `--no-open` if you want the script to open a browser.

Operator detail is in [`usage.md`](usage.md).

## Features

Only what the code on `main` does. The point of this tree is a modeler you can run locally and read, with the common steps as toolbar buttons instead of kernel calls.

- **Local and inspectable.** `scripts/phase1/viewer.py` serves `scripts/phase1/static/index.html`. Solids are built only through `scripts/phase0/safe.py` (pinned `usd-brep` 1.0.0, or OCCT when that kernel cannot do the operation). No account.
- **Toolbar.** Sketch, Create, Modify, Planes, Axes, Points, and Joints.
- **Sketch on the current work plane.** Line, circle, arc, rectangle, polygon, closed spline, projected body edges, and construction geometry. Constraints: coincident, horizontal, vertical, parallel, tangent, concentric, equal, distance, and radius. Under-constrained points drag. An over-constrained sketch names the conflicting constraints. Edit tools: trim, extend, offset, corner fillet, and mirror. Extrude or revolve the loop.
- **Create and modify.** Toolbar: box, extrude, revolve, sweep (presets `L`, `U`, `straight`, `zigzag`, `round_elbow`), loft, contour extrude, boolean, mirror, fillet, chamfer, shell, planar cut, move, press/pull, hole, rectangular pattern, circular pattern, and recognized unfillet. The script API in `safe.py` also builds a cylinder and a sphere. Raw `remove_fillet` stays refused.
- **Change a number and replay.** The left timeline edits a feature parameter (a number or an expression such as `d1*2`) and rebuilds from the root. A parameter table drives the whole timeline. A failed replay stops at the failing step and keeps the last good body. Save and Open store a JSON command log under `scripts/phase1/sessions/`, not a `.f3d` file.
- **Work features.** World XY/XZ/YZ planes, offset plane, plane from 3 points, plane from an axis and a point, midplane, world axes, axis from 2 points, axis from 2 planes, axis from an edge, origin, XYZ point, midpoint, and axis-plane intersection.
- **Open-chain joints you can drive.** Rigid, revolute, slider, cylindrical, pin-slot, planar, and ball. The file records UsdPhysics joints. Motion is Pinocchio forward kinematics, not PhysX and not contact. Joint limits stop the drive. A gear-style motion link applies a ratio. Closed loops are refused. Multi commits the current body as a named part. Arm plus Sequence runs the `arm_reach` study.
- **Export.** STEP and STL go through OCCT with a volume round-trip (`POST /api/export`). USD writes the open-chain assembly with UsdPhysics joints.

`scripts/phase0/harness.py` and `python3 scripts/phase1/viewer.py --check` cover those paths.

## Architecture

```mermaid
flowchart LR
  browser["Browser toolbar<br/>scripts/phase1/static/index.html"]
  viewer["viewer.py<br/>HTTP :8765"]
  history["history.py<br/>timeline and parameters"]
  sketch["sketch.py + solver.py"]
  safe["safe.py"]
  joints["joints.py"]
  usd["usd-brep 1.0.0"]
  occt["OCCT via OCP"]
  pin["Pinocchio + UsdPhysics"]
  browser --> viewer --> history
  history --> sketch
  history --> safe
  viewer --> joints
  safe --> usd
  safe --> occt
  joints --> pin
```

## Demo

Stills from the 2026-11-24 hands-on check. Notes are in [`docs/v3-test-report.md`](docs/v3-test-report.md).

![Box in the viewer](media/v3-test/01-box.png)

![Parameter-driven box](media/v3-test/02-params-box.png)

![Sketch offset extruded](media/v3-test/03-sketch-offset-extrude.png)

![Multi-part drive stopped at a joint limit](media/v3-test/04-multi-drive-limit.png)

![Gear motion link](media/v3-test/05-gears-link.png)

![USD export status](media/v3-test/06-export-usd-status.png)

![STEP export status](media/v3-test/07-export-step-status.png)

TODO: add a short GIF of the toolbar flow. This repository has PNG stills only. No GIF is checked in.

## Roadmap

Easier local modeling that is already on `main` is listed under Features. Items that are not in the code:

| Item | Status |
|---|---|
| Grok integration, so a person can ask for a modeling step in plain language. Nothing in this tree calls the Grok or xAI API. | 規劃中 |

Still out of scope for this tree, per [`docs/next-plan.md`](docs/next-plan.md): contact, PhysX, FEA, sheet metal, CAM, drawings, and Fusion `.f3d`.

## License

Apache License, Version 2.0. The full text is in [LICENSE](LICENSE).

Copyright 2026 Wen-Yen Hsu

Licensed under the Apache License, Version 2.0 (the "License");
you may not use this file except in compliance with the License.
You may obtain a copy of the License at

    http://www.apache.org/licenses/LICENSE-2.0

Unless required by applicable law or agreed to in writing, software
distributed under the License is distributed on an "AS IS" BASIS,
WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
See the License for the specific language governing permissions and
limitations under the License.
