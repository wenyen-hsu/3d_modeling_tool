"""Trim topology and independent analytic boundary residuals."""
import pytest

from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
from OCP.gp import gp_Dir, gp_Pln, gp_Pnt

from scripts.phase0 import safe
from scripts.phase1.smoke_form_f4_fixtures import trimmed_solid, trim_boundary_errors
from scripts.phase4 import tspline


@pytest.mark.parametrize("kind,loops", [("disk", 1), ("annulus", 2), ("cylinder", 2)])
def test_curved_trim_boundaries(kind, loops):
    body, face = trimmed_solid(kind)
    cage = tspline.form_from_brep_face(body, face, 8, 8, sampler=safe.face_uv_grid)
    errors = trim_boundary_errors(tspline.display_mesh(cage, level=2), kind)
    assert errors["loops"] == loops
    assert errors["to_trim"] < .1 and errors["from_trim"] < .1, errors
    if kind == "annulus":
        assert errors["min_radius"] > 2.9


def test_zero_area_face_and_invalid_selection():
    face = BRepBuilderAPI_MakeFace(gp_Pln(gp_Pnt(), gp_Dir(0, 0, 1)), 0., 0., 0., 10.).Face()
    with pytest.raises(safe.KernelAssertError, match="face_uv_grid: zero-area face"):
        safe.face_uv_grid(safe.Solid("occt", face), 0, 4, 4)
    body, _ = trimmed_solid("disk")
    for face_id in (-1, 999):
        with pytest.raises(safe.KernelAssertError, match="face index out of range"):
            safe.face_uv_grid(body, face_id, 4, 4)


def test_rectangular_output_is_unchanged():
    body = safe.box(length=10, width=10, height=10)
    grid = safe.face_uv_grid(body, 0, 3, 3)
    assert grid == [[[0., 10.-5*j, 5.*i] for j in range(3)] for i in range(3)]
