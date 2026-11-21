from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from OCP.TopoDS import TopoDS_Shape

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from phase0 import safe


class NativeIntersectionTests(unittest.TestCase):
    def test_common_uses_the_same_mass_integrator_as_solid_volume(self):
        left = safe.box((0, 0, 0), 2, 3, 4)
        right = safe.box((1, 0, 0), 2, 3, 4)
        with patch.object(safe, "_mass_properties", wraps=safe._mass_properties) as properties:
            self.assertAlmostEqual(safe.native_intersection_volume(left, right), 12, places=10)
        self.assertEqual(properties.call_count, 3)

    def test_disjoint_and_face_edge_point_contacts_have_zero_volume(self):
        left = safe.box((0, 0, 0), 2, 2, 2)
        for origin in ((3, 0, 0), (2, 0, 0), (2, 2, 0), (2, 2, 2)):
            with self.subTest(origin=origin):
                self.assertEqual(safe.native_intersection_volume(left, safe.box(origin, 2, 2, 2)), 0)

    def test_invalid_or_non_native_bodies_are_rejected(self):
        valid = safe.box((0, 0, 0), 2, 2, 2)
        for invalid in (safe.Solid("usd-brep", None), safe.Solid("occt", TopoDS_Shape())):
            with self.subTest(backend=invalid.backend), self.assertRaises(safe.MeasurementUnavailable):
                safe.native_intersection_volume(valid, invalid)

    def test_kernel_failure_is_not_reported_as_zero_intersection(self):
        body = safe.box((0, 0, 0), 2, 2, 2)
        with patch("OCP.BRepAlgoAPI.BRepAlgoAPI_Common", side_effect=RuntimeError("common failed")):
            with self.assertRaisesRegex(safe.MeasurementUnavailable, "common operation failed"):
                safe.native_intersection_volume(body, body)


if __name__ == "__main__":
    unittest.main()
