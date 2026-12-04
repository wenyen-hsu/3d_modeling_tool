const positiveErrors = {
  en: {
    "diameters: must be positive": "Segment diameters [mm] must be positive.",
    "length: must be positive": "Length must be positive.",
    "radius: must be positive": "Radius (mm) must be positive.",
    "scale: must be positive": "Scale must be positive.",
    "thickness: must be positive": "Thickness must be positive.",
    "tolerance: must be positive": "Tolerance must be positive.",
    "width: must be positive": "Width must be positive.",
  },
  "zh-TW": {
    "diameters: must be positive": "各路徑區段直徑 [mm]必須為正值。",
    "length: must be positive": "長度必須為正值。",
    "radius: must be positive": "半徑 (mm)必須為正值。",
    "scale: must be positive": "比例必須為正值。",
    "thickness: must be positive": "厚度必須為正值。",
    "tolerance: must be positive": "公差必須為正值。",
    "width: must be positive": "寬度必須為正值。",
  },
};

export function expectedFormFailureMessage(locale, rawError) {
  if (!/^[A-Za-z][A-Za-z0-9_]*: must be positive$/.test(rawError)) return rawError;
  const expected = positiveErrors[locale]?.[rawError];
  if (!expected) throw new Error(`Missing literal positive-field status for ${locale}: ${rawError}`);
  return expected;
}
