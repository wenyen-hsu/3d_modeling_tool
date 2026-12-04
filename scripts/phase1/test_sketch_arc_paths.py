from __future__ import annotations

import math
import unittest

from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge, BRepBuilderAPI_MakeFace, BRepBuilderAPI_MakeWire
from OCP.BRepPrimAPI import BRepPrimAPI_MakePrism
from OCP.gp import gp_Ax1, gp_Ax2, gp_Circ, gp_Dir, gp_Pnt, gp_Vec

import viewer
from test_construction_pattern import generated
from test_linked_path_pattern import center
from test_step_import_export import _metrics, _read_step_solids

sketch = viewer._hist._sketch


def definition(mode):
    sk = sketch.empty_sketch()
    sk['plane'] = dict(origin=[0, 0, 0], normal=[0, 0, 1], xdir=[1, 0, 0])
    points = [[20, 0], [math.sqrt(200), math.sqrt(200)], [0, 20]] if mode == 'three_point' else [[0, 0], [20, 0], [0, 20]]
    sketch.add_arc(sk, points, 'named-arc', mode)
    return sk


class SketchArcPathTests(unittest.TestCase):
    def test_legacy_arc_editor_keeps_references_and_exact_step_geometry(self):
        session = viewer.Session()
        sk = sketch.empty_sketch()
        aid = sketch._tools().arc_center_point(sk, [0, 0], [5, 0], [-5, 0])
        references = {key: sk['arcs'][aid][key] for key in ('center', 'start', 'end')}
        session.apply('sketch', sk)
        payload = session.sketch_action('update_arc', {'id': aid, 'mode': 'center_start_end',
            'points': [[0, 0], [6, 0], [-6, 0]]})
        self.assertTrue(payload['ok'], payload.get('error'))
        arc = payload['sketch']['arcs'][aid]
        self.assertEqual({key: arc[key] for key in references}, references)
        self.vector(arc['circle'], [0, 0, 6])
        before = session.save_document()
        with self.assertRaisesRegex(sketch.SolverError, 'arc radius and sweep must be nonzero'):
            session.sketch_action('update_arc', {'id': aid, 'mode': 'center_start_end',
                'points': [[0, 0], [0, 0], [-6, 0]]})
        self.assertEqual(session.save_document(), before)
        session.sketch_action('line', {'a': [-6, 0], 'b': [6, 0]})
        regions = session.payload()['sketch']['regions']
        session.apply('sketch_extrude', {'distance': 2, 'region_ids': [regions[0]['id']], 'result_mode': 'separate'})
        arc_edge = BRepBuilderAPI_MakeEdge(gp_Circ(gp_Ax2(gp_Pnt(), gp_Dir(0, 0, 1)), 6), 0, math.pi).Edge()
        chord = BRepBuilderAPI_MakeEdge(gp_Pnt(-6, 0, 0), gp_Pnt(6, 0, 0)).Edge()
        wire = BRepBuilderAPI_MakeWire(arc_edge, chord).Wire()
        oracle = BRepPrimAPI_MakePrism(BRepBuilderAPI_MakeFace(wire).Face(), gp_Vec(0, 0, 2)).Shape()
        solids = _read_step_solids(session.export_step('active'))
        self.assertEqual(len(solids), 1)
        actual, expected = _metrics(solids[0]), _metrics(oracle)
        self.assertTrue(actual['valid'])
        self.assertAlmostEqual(actual['volume'], expected['volume'], places=6)
        self.vector(actual['centroid'], expected['centroid'])

    def vector(self, actual, expected):
        for a, b in zip(actual, expected):
            self.assertAlmostEqual(a, b, places=6)

    def edge_path(self, safe, plane):
        axis = gp_Ax2(gp_Pnt(*plane['origin']), gp_Dir(*plane['normal']), gp_Dir(*plane['xdir']))
        edge = BRepBuilderAPI_MakeEdge(gp_Circ(axis, 20), 0, math.pi/2).Edge()
        start = gp_Pnt(*safe.plane_point_uv(plane, 20, 0))
        end = gp_Pnt(*safe.plane_point_uv(plane, 0, 20))
        wire = BRepBuilderAPI_MakeWire(edge, BRepBuilderAPI_MakeEdge(end, start).Edge()).Wire()
        body = safe.Solid('occt', BRepPrimAPI_MakePrism(BRepBuilderAPI_MakeFace(wire).Face(), gp_Vec(*plane['normal'])).Shape())
        return safe.edge_path_wire(body, safe.edge_path_reference(edge))

    def test_exact_edge_parity_all_frames_and_traversal_on_work_planes(self):
        safe = viewer._hist._load_safe()
        for mode in ('three_point', 'center_start_end'):
            for tilted in (False, True):
                sk = definition(mode)
                if tilted:
                    sk['plane'].update(origin=[3, -2, 5], normal=[0, 1, 0], xdir=[1, 0, 0])
                arc = safe.sketch_path_wire(sk, 'named-arc')
                edge = self.edge_path(safe, sk['plane'])
                for reverse in (False, True):
                    for fraction in (1, 0.5):
                        for orientation, banking, bank in [('identical', 'minimal', 0)] + [
                            ('path_direction', kind, angle) for kind in ('minimal', 'frenet', 'fixed_up') for angle in (0, 90)
                        ]:
                            args = dict(count=3, orientation=orientation, banking=banking, bank_deg=bank,
                                        reverse=reverse, path_fraction=fraction, up_vector=sk['plane']['normal'])
                            actual = safe._path_transforms(curve=arc, **args)
                            expected = safe._path_transforms(curve=edge, **args)
                            for a, b in zip(actual, expected):
                                self.vector([a.Value(i, j) for i in range(1, 4) for j in range(1, 5)],
                                            [b.Value(i, j) for i in range(1, 4) for j in range(1, 5)])
        print('sketch arc paths: both modes match native edge stations/frames; reverse/partial, keep/follow, all banking modes')

    def test_solid_and_construction_history_fixture_and_reopen(self):
        for mode in ('three_point', 'center_start_end'):
            for construction in (False, True):
                for banking in ('minimal', 'frenet', 'fixed_up'):
                    session = viewer.Session()
                    session.apply('box', {'origin': [20, 0, 0], 'length': 10, 'width': 10, 'height': 10})
                    session.apply('sketch', definition(mode))
                    source_id = session.dag.order[-1]
                    source_center = center(session.dag.body)
                    args = dict(path_source='sketch', path_sketch_id=source_id, path_curve_ref='named-arc', count=3,
                                orientation='path_direction', banking=banking, up_vector=[0, 0, 1])
                    op = 'pattern_construction' if construction else 'pattern_path'
                    if construction:
                        args.update(layout='path', seed_kind='plane', seed_ref='world-yz')
                    session.apply(op, args)
                    nid = session.dag.order[-1]
                    if construction:
                        self.assertEqual(len(session.dag.bodies), 1)
                        copies = list(generated(session, nid).values())
                        for item, angle in zip(copies, (math.pi/4, math.pi/2)):
                            self.vector(item['normal'], [math.cos(angle), math.sin(angle), 0])
                    else:
                        self.assertAlmostEqual(sum(b.volume() for b in session.dag.bodies.values()), 3000, places=6)
                        for i, angle in enumerate((math.pi/4, math.pi/2), 1):
                            body = session.dag.bodies[viewer._hist._generated_body_id(nid, i)]
                            offset = gp_Vec(*(source_center[j] - (20 if j == 0 else 0) for j in range(3)))
                            expected = [20*math.cos(angle), 20*math.sin(angle), 0]
                            rotated = offset.Rotated(gp_Ax1(gp_Pnt(), gp_Dir(0, 0, 1)), angle)
                            self.vector(center(body), [expected[j]+rotated.Coord()[j] for j in range(3)])
                    before = session.save_document()
                    reopened = viewer.Session()
                    reopened.load_document(before)
                    self.assertEqual(reopened.dag.nodes[nid].params['path_curve_ref'], 'named-arc')
                    session.edit(nid, {'reverse': True, 'path_fraction': 0.5, 'bank_deg': 90})
                    session.undo(); session.redo()
                    self.assertTrue(session.dag.nodes[nid].params['reverse'])
                    snapshot = session.save_document()
                    for invalid in ('missing-arc', ''):
                        with self.assertRaises(viewer.HistoryReplayError):
                            session.edit(nid, {'path_curve_ref': invalid})
                        self.assertEqual(session.save_document(), snapshot)
        print('radius-20 named sketch arcs: count=3 stations 0/45/90 degrees, solid volume=3000; construction follow normals match')

    def test_mirrored_clockwise_arc_traversal(self):
        safe = viewer._hist._load_safe()
        sk = definition('center_start_end')
        axis = sketch.add_line(sk, [0, -1], [0, 1])
        result = sketch.entity_pattern(sk, 'mirror', {'entities': ['named-arc'], 'axis_ref': axis})
        arc = result['owned']['arcs'][0]
        transforms = safe._path_transforms(curve=safe.sketch_path_wire(sk, arc), count=3)
        for transform, angle in zip(transforms, (math.pi/4, math.pi/2)):
            self.vector(gp_Pnt(-20, 0, 0).Transformed(transform).Coord(), [-20*math.cos(angle), 20*math.sin(angle), 0])


if __name__ == '__main__':
    unittest.main()
