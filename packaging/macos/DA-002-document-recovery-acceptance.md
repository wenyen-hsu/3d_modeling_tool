# DA-002 document recovery acceptance

## Source/native checks

Run from the DA-002 worktree with the selected native Python environment:

```bash
python scripts/phase1/test_document_recovery.py
bash scripts/phase1/test_document_recovery_http.sh
python scripts/phase1/viewer.py --check
python scripts/phase1/test_undo_redo.py
node --test scripts/phase1/test_document_recovery_ui.mjs
node --test scripts/phase1/test_ui_i18n.mjs
python packaging/macos/tests/test_backend.py
```

The document recovery runner prints the full source commit SHA, selected geometry backend, and installed OCP/USD/Pin distribution versions before its native tests. These are source-level checks; they do not test an installed macOS app.

The checked-in legacy fixture is `scripts/phase1/fixtures/da002-box-100-v1.cadworkbench.json`: a version 1 box history with 100 nodes (one 4 × 3 × 2 mm box and 99 translations), 24 mm³ volume, and expected bounds `[0.99, 0, 0]` to `[4.99, 3, 2]`. The test runner creates a truncated copy in a temporary directory and exercises version 2 rewrite/reopen without retaining generated evidence.

## Installed macOS UI recipe

Build and launch the packaged app using the environment and build steps in `packaging/macos/README.md`. Record the app's `BUILD_INFO.json` source SHA and the kernel/solver distribution versions printed by the source runner separately; neither is implied by source/native test success.

1. In English, Open `scripts/phase1/fixtures/da002-box-100-v1.cadworkbench.json`. Verify 100 history features, 24 mm³ volume, expected bounds, and visible “Migrated v1 → v2” status with SHA-256.
2. Choose **Save + download**. Inspect the downloaded JSON: version 2, required SHA-256 integrity block, 100 history nodes. Open that download and verify the same model and checksum with “Verified v2” status.
3. Make an unsaved edit, quit and relaunch the app, then choose **Recover last saved**. Verify the explicitly saved 100-feature model is restored with “Recovered saved backup” status. The app must not silently restore unsaved work.
4. Create a temporary truncated copy without adding a tracked artifact:

   ```bash
   python -c 'from pathlib import Path; p=Path("scripts/phase1/fixtures/da002-box-100-v1.cadworkbench.json"); Path("/tmp/da002-truncated.cadworkbench.json").write_bytes(p.read_bytes()[:-10])'
   ```

   Open the truncated copy. Verify the active model remains unchanged, a localized error is shown, and the recovery button remains available; recover the last explicit save.
5. Switch to Traditional Chinese and verify Save, Open, Recover, backup-scope guidance, migration/verification/recovery status, and error text are localized.

The durable backup is the single latest explicit Save, stored as `last-saved-document.cadworkbench.json` beside `preferences.json` in the app-data directory. Open and Recover do not rewrite it. SHA-256 detects accidental corruption only; it is not authenticity protection.
