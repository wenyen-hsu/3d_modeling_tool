"""Project script files copied into the Mac bundle; test-only harnesses stay out."""

from __future__ import annotations

from pathlib import Path

TEST_HARNESS_FILES = (
    "scripts/phase1/smoke_f1_ui_server.py",
    "scripts/phase1/test_f1_rows.py",
    "scripts/phase1/test_f1_rows_ui.mjs",
)
TEST_HOOKS_FLAG = "CADWORKBENCH_F1_TEST_HOOKS"


def project_script_datas(repo_root: Path) -> list[tuple[str, str]]:
    root = Path(repo_root)
    datas = []
    for path in sorted((root / "scripts").rglob("*")):
        rel = path.relative_to(root)
        if path.is_file() and "__pycache__" not in rel.parts and rel.as_posix() not in TEST_HARNESS_FILES:
            datas.append((str(path), str(Path("project") / rel.parent)))
    return datas
