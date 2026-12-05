# Contributing

The goal of this project is to build open-source 3D modeling software that is easier for everyone to use. Anyone should be able to go from a 2D sketch and a timeline replay to STEP, STL, and USD export on their own machine, without a closed CAD account.

Outside contributions are welcome when they make that path easier to set up, run, or understand. The setup, tests, and boundaries below are the way in.

This tree is a local solid modeler. Solids go through `scripts/phase0/safe.py` only. Do not switch the kernel, and do not import `usd_brep` from the viewer, history, sketch, or joint modules.

## Setup

Python 3.12. The `usd-brep` wheel used here is `cp312`.

```bash
python3 -m pip install -r requirements.txt
python3 -m pip install 'cadquery-ocp==7.8.1.1.post1'
```

`requirements.txt` pins `usd-brep==1.0.0`, `pin==4.1.0`, and `usd-core==26.8`. It does not pin the OCCT bindings. Revolve, booleans, fillets, and STEP/STL export import `OCP`, which `cadquery-ocp` provides. Both commands were run on Python 3.12.3 before the checks below were treated as the gate.

## Tests

```bash
python3 scripts/phase0/harness.py
python3 scripts/phase1/viewer.py --check
```

`harness.py` is the script-level solid check. `viewer.py --check` runs the session operations and exits. Both must pass before a change is ready.

Optional server smoke, same flags the CI job uses:

```bash
python3 scripts/phase1/viewer.py --host 127.0.0.1 --port 8765 --no-open
```

That process serves http://127.0.0.1:8765/ until you stop it. A smoke check requests `/` and `/api/session`, then stops the process.

`harness.py --refusals-only` checks refused kernel APIs and does not import `usd-brep`. `harness.py --kernel-bugs` reproduces raw usd-brep defects and is not the default gate.

## Pull requests

1. Branch from `main`.
2. Run the two commands in Tests.
3. Open a pull request into `main`. Say what changed, and paste the commands and their results.
4. Do not rewrite published history, and do not force-push `main`.

Operator notes live in `usage.md`. Product limits live in `docs/next-plan.md`.

## Style

Match the surrounding file.

- Python 3.12, with `from __future__ import annotations` where the file already uses it.
- Type hints on public functions.
- The viewer may call `scripts/phase0/safe.py` only for solids. `scripts/phase1/viewer.py` rejects a direct `usd_brep` import in the phase modules.
- Keep destructive operations behind the manifold and volume checks in `safe.py`.
- Do not expose the raw `remove_fillet` API. `safe.py` refuses it.
- Do not add a dependency unless the change needs it. Pin it the way `requirements.txt` pins the kernel.
- Prefer the existing `scripts/phase0` through `scripts/phase5` layout.
