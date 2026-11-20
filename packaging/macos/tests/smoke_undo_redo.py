from __future__ import annotations

import copy
import json
import platform
import subprocess
import sys
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts" / "phase1"))

from viewer import HistoryReplayError, Session


FIXTURE = ROOT / "scripts" / "phase1" / "fixtures" / "hi005-box.cadworkbench.json"


def verify_state(session: Session, expected_count: int, expected_volume: float, label: str) -> None:
    count = len(session.dag.order)
    volume = session.dag.body.volume() if session.dag.body is not None else 0.0
    if count != expected_count or abs(volume - expected_volume) > 1e-9:
        raise RuntimeError(
            f"{label}: expected nodes={expected_count}, volume={expected_volume}; "
            f"got nodes={count}, volume={volume}"
        )
    print(f"PASS {label}: nodes={count}, native_volume_mm3={volume:.12g}")


def dependency_version(distributions: tuple[str, ...]) -> tuple[str, str]:
    for distribution in distributions:
        try:
            return distribution, version(distribution)
        except PackageNotFoundError:
            continue
    raise RuntimeError(f"missing dependency metadata for {' or '.join(distributions)}")


def main() -> int:
    if sys.platform != "darwin":
        raise RuntimeError("HI-005 Mac source acceptance must run on macOS")
    status = subprocess.run(
        ["git", "status", "--porcelain", "--untracked-files=all"],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    if status:
        raise RuntimeError("run the Mac acceptance verifier from a clean source checkout")
    source_sha = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    print(f"source_sha={source_sha}")
    macos_release, _, machine = platform.mac_ver()
    macos_build = subprocess.run(
        ["sw_vers", "-buildVersion"], check=True, capture_output=True, text=True
    ).stdout.strip()
    print(f"macOS_release={macos_release}")
    print(f"macOS_build={macos_build}")
    print(f"machine={machine}")
    print("verification_scope=source-only; packaged application and UI are not exercised")

    session = Session()
    fixture = json.loads(FIXTURE.read_text(encoding="utf-8"))
    session.load_document(fixture)
    backend = session.dag.body.backend
    if backend not in ("usd-brep", "occt"):
        raise RuntimeError(f"unsupported native geometry backend: {backend}")
    print(f"native_backend={backend}")
    kernel_distributions = ("usd-brep",) if backend == "usd-brep" else (
        "cadquery-ocp",
        "cadquery-ocp-novtk",
    )
    kernel_distribution, kernel_version = dependency_version(kernel_distributions)
    solver_distribution, solver_version = dependency_version(("pin",))
    print(f"kernel_dependency={kernel_distribution}=={kernel_version}")
    print(f"solver_dependency={solver_distribution}=={solver_version}")
    verify_state(session, 1, 24.0, "fixture")

    recorded = [(1, 24.0)]
    session.edit("n1", {"length": 5.0})
    verify_state(session, 1, 30.0, "edit 1")
    recorded.append((len(session.dag.order), session.dag.body.volume()))
    session.apply(
        "press_pull",
        {
            "distance": 5.0 / 3.0,
            "query": {"kind": "face", "near": [5.0, 1.5, 1.0], "normal": [1.0, 0.0, 0.0]},
        },
    )
    verify_state(session, 2, 40.0, "apply 2")
    recorded.append((len(session.dag.order), session.dag.body.volume()))
    session.edit("n2", {"distance": 2.5})
    verify_state(session, 2, 45.0, "edit 3")
    recorded.append((len(session.dag.order), session.dag.body.volume()))

    session.undo()
    verify_state(session, *recorded[2], "undo 1")
    session.undo()
    verify_state(session, *recorded[1], "undo 2")
    session.redo()
    verify_state(session, *recorded[2], "redo 1")

    before_failure = copy.deepcopy(session.save_document())
    try:
        session.edit("n1", {"length": 0.0})
    except HistoryReplayError:
        pass
    else:
        raise RuntimeError("invalid edit unexpectedly succeeded")
    if session.save_document() != before_failure:
        raise RuntimeError("failed edit changed the model or undo/redo state")
    print("PASS failed edit preserves model and stacks")

    document = session.save_document()
    reopened = Session()
    reopened.load_document(copy.deepcopy(document))
    if reopened.save_document() != document:
        raise RuntimeError("save/reopen changed document or undo/redo stacks")
    verify_state(reopened, *recorded[2], "save/reopen")
    reopened.undo()
    verify_state(reopened, *recorded[1], "reopened undo")
    reopened.redo()
    verify_state(reopened, *recorded[2], "reopened redo")
    print("PASS HI-005 native undo/redo acceptance")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"FAIL HI-005 native undo/redo acceptance: {exc}", file=sys.stderr)
        raise SystemExit(1)
