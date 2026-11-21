from __future__ import annotations

import copy
import math
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import viewer
from test_construction_pattern import native_hash, generated
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge, BRepBuilderAPI_MakeWire
from OCP.GeomAPI import GeomAPI_PointsToBSpline
from OCP.TColgp import TColgp_Array1OfPnt
from OCP.gp import gp_Pnt, gp_Vec

sketch = viewer._hist._sketch


def model(session):
    return {key: value for key, value in session.save_document().items() if key not in ('undo_redo', 'integrity')}


class ArcBankingTests(unittest.TestCase):
    def vector(self, actual, expected, places=6):
        for a, b in zip(actual, expected):
            self.assertAlmostEqual(a, b, places=places)

    def test_arc_modes_and_exact_d_profile(self):
        for middle, places in ((math.sqrt(50), 6), (7.0711, 3)):
            sk = sketch.empty_sketch()
            aid = sketch.add_arc(sk, [[10, 0], [middle, middle], [0, 10]])
            self.vector(sketch._solver.arc_circle([sk['points'][p] for p in sk['arcs'][aid]['points']]), [0, 0, 10], places)
        sk = sketch.empty_sketch()
        aid = sketch.add_arc(sk, [[0, 0], [5, 0], [0, 7]], mode='center_start_end')
        self.vector(sk['points'][sk['arcs'][aid]['points'][-1]], [0, 5])
        self.vector(sketch._solver.arc_circle([sk['points'][p] for p in sk['arcs'][aid]['points']], 'center_start_end'), [0, 0, 5])
        for mode, points in (('three_point', [[5, 0], [0, 5], [-5, 0]]), ('center_start_end', [[0, 0], [5, 0], [-5, 0]])):
            session = viewer.Session()
            blank = sketch.empty_sketch(); sketch.add_point(blank, 5, 0)
            session.apply('sketch', blank)
            payload = session.sketch_action('arc', {'points': points, 'mode': mode, 'id': 'd-arc'})
            self.assertTrue(payload['ok'])
            self.vector(payload['sketch']['arcs']['d-arc']['circle'], [0, 0, 5])
            session.sketch_action('line', {'a': [-5, 0], 'b': [5, 0]})
            session.apply('sketch_extrude', {'distance': 2})
            self.assertAlmostEqual(session.dag.body.volume(), 25*math.pi, places=6)
            points = [[5, 0], [0, 6], [-5, 0]] if mode == 'three_point' else [[0, 1], [5, 0], [-5, 0]]
            session.sketch_action('update_arc', {'points': points, 'mode': mode, 'id': 'd-arc', 'node_id': session.dag.sketch_node_id()})
            cy, radius = (11/12, 61/12) if mode == 'three_point' else (1, math.sqrt(26))
            sweep = math.pi+2*math.atan(cy/5)
            self.assertAlmostEqual(session.dag.body.volume(), radius*radius*(sweep-math.sin(sweep)), places=6)
        print('arc fixtures: three-point r=10; center-start-end r=5; D profile extrusion=25*pi')

    def test_arc_constraints_mirror_patterns_and_source_edit(self):
        for mode, points in (('three_point', [[5, 0], [math.sqrt(12.5), math.sqrt(12.5)], [0, 5]]),
                             ('center_start_end', [[0, 0], [5, 0], [0, 5]])):
            sk = sketch.empty_sketch()
            aid = sketch.add_arc(sk, points, 'arc', mode)
            line = sketch.add_line(sk, [5, -2], [5, 2])
            sketch.add_constraint(sk, 'tangent', a=line, b=aid)
            dim = sketch.add_constraint(sk, 'radius', a=aid, value=5)
            point = sketch.add_point(sk, 0, 5)
            sketch.add_constraint(sk, 'coincident', a=point, b=aid)
            self.assertTrue(sketch.solve(sk)['ok'])
            sketch.update_constraint(sk, dim['id'], {'value': 6})
            self.assertTrue(sketch.solve(sk)['ok'])
            system = sketch.to_system(sk)
            self.assertAlmostEqual(system._circle(system._pack(), system._var_index()[1], aid)[-1], 6, places=6)
        sk = sketch.empty_sketch()
        sketch.add_arc(sk, [[10, 0], [15, 0], [10, 5]], 'arc', 'center_start_end')
        sketch.entity_pattern(sk, 'mirror', {'entities': ['arc'], 'axis_start': [0, -10], 'axis_end': [0, 10]})
        copied = next(a for a in sk['arcs'] if a != 'arc')
        self.assertTrue(sk['arcs'][copied]['clockwise'])
        sketch.add_arc(sk, [[12, 0], [18, 0], [12, 6]], 'arc', 'center_start_end', update=True)
        for p, q in zip(sk['arcs']['arc']['points'], sk['arcs'][copied]['points']):
            self.vector(sk['points'][q], [-sk['points'][p][0], sk['points'][p][1]])
        safe = viewer._hist._load_safe()
        edges = safe._sketch_profile_edges(sk)
        from OCP.BRepGProp import BRepGProp
        from OCP.GProp import GProp_GProps
        for ident, edge in edges:
            if ident in ('arc', copied):
                props = GProp_GProps()
                BRepGProp.LinearProperties_s(edge, props)
                self.assertAlmostEqual(props.Mass(), 3*math.pi, places=6)
        for kind, params in (('rect', {'count_u': 3, 'spacing_u': 30}), ('circ', {'count': 4, 'center': [0, 0]})):
            base = sketch.empty_sketch()
            sketch.add_arc(base, [[10, 0], [15, 0], [10, 5]], 'arc', 'center_start_end')
            sketch.entity_pattern(base, kind, {'entities': ['arc'], **params})
            self.assertEqual(len(base['arcs']), 3 if kind == 'rect' else 4)
            self.assertTrue(sketch.solve(base)['ok'])
        intrinsic = sketch.empty_sketch()
        sketch.add_arc(intrinsic, [[0, 0], [5, 0], [0, 5]], 'arc', 'center_start_end')
        center, start, end = intrinsic['arcs']['arc']['points']
        sketch.add_constraint(intrinsic, 'radius', a='arc', value=5)
        duplicate = sketch.add_constraint(intrinsic, 'distance', a=center, b=end, value=5)
        self.assertIn(duplicate['id'], sketch.solve(intrinsic)['redundant_constraint_ids'])

    def test_arc_edit_persistence_undo_and_invalid_transaction(self):
        session = viewer.Session()
        session.apply('box')
        session.apply('sketch', sketch.empty_sketch())
        session.sketch_action('arc', {'points': [[0, 0], [5, 0], [0, 5]], 'mode': 'center_start_end', 'id': 'arc'})
        original = model(session)
        session.sketch_action('update_arc', {'points': [[0, 0], [6, 0], [0, 6]], 'mode': 'center_start_end', 'id': 'arc', 'node_id': session.dag.sketch_node_id()})
        edited = session.save_document()
        session.undo(); self.assertEqual(model(session), original)
        session.redo(); self.assertEqual(model(session), {k: v for k, v in edited.items() if k not in ('undo_redo', 'integrity')})
        reopened = viewer.Session(); reopened.load_document(edited)
        self.assertEqual(reopened.save_document(), edited)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            session.document_backup_path = root/'backup.json'; session.save_document_to_backup()
            before = native_hash(session.dag.body, root/'before.brep')
            backup = session.document_backup_path.read_bytes()
            for data in ({'points': [[0, 0], [1, 1], [2, 2]]}, {'points': [[0, 0], [0, 0], [0, 5]], 'mode': 'center_start_end'}, {'points': []}):
                with self.assertRaises(Exception): session.sketch_action('arc', data)
                self.assertEqual(session.save_document(), edited)
                self.assertEqual(native_hash(session.dag.body, root/'after.brep'), before)
                self.assertEqual(session.document_backup_path.read_bytes(), backup)

    def test_straight_terminal_twist_and_planar_fixed_up(self):
        safe = viewer._hist._load_safe()
        transforms = safe._path_transforms(count=3, orientation='path_direction', bank_deg=90)
        self.vector(gp_Vec(0, 1, 0).Transformed(transforms[-1]).Coord(), [0, 0, 1])
        self.vector(gp_Vec(0, 1, 0).Transformed(transforms[0]).Coord(), [0, math.sqrt(.5), math.sqrt(.5)])
        from OCP.gp import gp_Ax2, gp_Circ, gp_Dir
        curve = BRepBuilderAPI_MakeWire(BRepBuilderAPI_MakeEdge(gp_Circ(gp_Ax2(gp_Pnt(), gp_Dir(0, 0, 1)), 20), 0, math.pi/2).Edge()).Wire()
        common = dict(curve=curve, count=3, orientation='path_direction')
        a, b = safe._path_transforms(**common), safe._path_transforms(**common, banking='fixed_up')
        for x, y in zip(a, b):
            for row in range(1, 4):
                self.vector([x.Value(row, i) for i in range(1, 5)], [y.Value(row, i) for i in range(1, 5)])
        # A straight Frenet path uses the deterministic minimal-rotation fallback.
        for tr in safe._path_transforms(count=2, orientation='path_direction', banking='frenet'):
            self.vector(gp_Vec(0, 1, 0).Transformed(tr).Coord(), [0, 1, 0])
        print('path banking: fixed-up +Z quarter arc equals minimal; straight terminal twist=90 degrees')

    def test_spatial_bspline_frenet_differs_from_minimal(self):
        safe = viewer._hist._load_safe()
        poles = TColgp_Array1OfPnt(1, 9)
        for i in range(9):
            theta = i*math.pi/4
            poles.SetValue(i+1, gp_Pnt(20*math.cos(theta), 20*math.sin(theta), i*4))
        curve = BRepBuilderAPI_MakeWire(BRepBuilderAPI_MakeEdge(GeomAPI_PointsToBSpline(poles).Curve()).Edge()).Wire()
        common = dict(curve=curve, count=5, orientation='path_direction')
        a, b = safe._path_transforms(**common), safe._path_transforms(**common, banking='frenet')
        difference = max(abs(x.Value(r, c)-y.Value(r, c)) for x, y in zip(a, b) for r in range(1, 4) for c in range(1, 4))
        self.assertGreater(difference, .1)
        print(f'spatial BSpline Frenet/minimal rotation difference={difference:.6f}')

    def test_path_and_construction_edit_reopen_undo_and_transaction(self):
        for op in ('pattern_path', 'pattern_construction'):
            session = viewer.Session(); session.apply('box', {'length': 2, 'width': 3, 'height': 4})
            args = {'count': 3, 'orientation': 'path_direction', 'bank_deg': 90}
            if op == 'pattern_construction':
                session.apply('plane_xz')
                args.update(seed_kind='plane', seed_ref='world-xz', layout='path')
            session.apply(op, args); node = session.dag.order[-1]
            if op == 'pattern_path':
                lo, hi = list(session.dag.bodies.values())[-1].bounding_box(True)
                self.assertAlmostEqual(hi[1]-lo[1], 4, places=6)
                self.assertAlmostEqual(hi[2]-lo[2], 3, places=6)
            else:
                planes = list(generated(session, node, 'plane').values())
                self.vector(planes[-1]['normal'], [0, 0, 1])
                self.assertEqual(len(session.dag.bodies), 1)
            original = model(session)
            session.edit(node, {'banking': 'frenet', 'bank_deg': 45})
            edited = session.save_document()
            session.undo(); self.assertEqual(model(session), original)
            session.redo(); self.assertEqual(model(session), {k: v for k, v in edited.items() if k not in ('undo_redo', 'integrity')})
            reopened = viewer.Session(); reopened.load_document(edited)
            self.assertEqual(reopened.save_document(), edited)
            with tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                session.document_backup_path = root/'backup.json'; session.save_document_to_backup()
                backup = session.document_backup_path.read_bytes()
                hashes = {key: native_hash(body, root/f'{key}.brep') for key, body in session.dag.bodies.items()}
                selection = copy.deepcopy(session.dag.selection)
                works = copy.deepcopy(session.dag.works.as_dict())
                for bad in ({'banking': 'fixed_up', 'up_vector': [1, 0, 0]}, {'bank_deg': float('nan')}, {'bank_deg': float('inf')}, {'banking': 'unknown'}):
                    with self.assertRaises(viewer.HistoryReplayError): session.edit(node, bad)
                    self.assertEqual(session.save_document(), edited)
                    self.assertEqual(session.dag.selection, selection)
                    self.assertEqual(session.dag.works.as_dict(), works)
                    self.assertEqual(session.document_backup_path.read_bytes(), backup)
                    for key, body in session.dag.bodies.items(): self.assertEqual(native_hash(body, root/f'{key}-after.brep'), hashes[key])


if __name__ == '__main__':
    unittest.main()
