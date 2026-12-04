// Reuse the trusted-input runner, including visible Reset/Save/Open controls.
// Native OCCT readback uses the actual visible Export STEP button's download.
process.env.FORM_F4_RECIPE_FILE = "scripts/phase1/test_form_f4_r2_rows.py";
await import("./test_form_f4_rows_browser.mjs");
