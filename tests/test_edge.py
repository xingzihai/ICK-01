import json
from pathlib import Path
import unittest

from tools.edge_annotation import coverage
from tools.edge_report import check_bench, check_store
from tools.edge_store import check_flow, floorplan, TCL

ROOT = Path(__file__).resolve().parents[1]


def get(name):
    return json.loads((ROOT/'results'/(name+'.json')).read_text())


class PhysicalAcceptance(unittest.TestCase):
    def test_mask_and_backpressure_regression(self):
        w = get('edge_wide')
        old = get('shared_summary')
        for ix, field in [(4,'high_toggles'), (5,'low_toggles'), (6,'compute_edges'),
                          (6,'weight_edges'), (6,'blocked0'), (12,'compute_edges')]:
            with self.subTest(job=ix, field=field):
                mutated = get('edge_wide')
                mutated['jobs'][ix][field] += 1
                with self.assertRaises(ValueError):
                    check_bench(mutated,'wide',w,old)

    def test_floorplan_preserves_io_budget(self):
        tcl = TCL.read_text()
        def constraints(source):
            return source[source.index('create_clock'):source.index('set block')]
        self.assertEqual(constraints(tcl),constraints(floorplan(tcl)))
        with self.assertRaises(ValueError):
            floorplan(floorplan(tcl))

    def test_allow_only_recorded_baseline_error(self):
        s = '[ERROR RSZ-0060] Max buffer count reached.\nSTORE_HOLD_LIMIT RSZ-0060\n'
        self.assertTrue(check_flow(s,None))
        for log,pad in [(s,True), (s.splitlines()[0],None), (s+'[ERROR PDN-0179] X',None)]:
            with self.assertRaises(ValueError):
                check_flow(log,pad)

    def test_parasitic_coverage(self):
        de = ('v\nCOMPONENTS 1 ;\n    - d DFF_X1 + PLACED ( 0 0 ) N ;\nEND COMPONENTS\n'
              'NETS 2 ;\n    - a ( d Q ) ( PIN x ) + USE SIGNAL ;\n'
              '    - b ( d QN ) + USE SIGNAL ;\nEND NETS')
        sp = '*1 a\n*D_NET *1 0.12\n'
        st = 'Found 1 unannotated drivers.\n d/QN\nFound 0 partially unannotated drivers.\n'
        self.assertEqual(coverage(de,sp,st)['loaded_nets'],1)
        for spef,sta in [(sp+sp,st), (sp.replace(' a',' b'),st), (sp,st.replace('QN','Q')),
                         (sp,st.replace('0 partially','1 partially'))]:
            with self.assertRaises(ValueError):
                coverage(de,spef,sta)

    def test_cannot_waive_route_coverage(self):
        a = get('edge_padded_detailed')
        mem = get('compact_store')['cases'][1]
        for key in ('loaded_missing','partially_missing','loaded_nets'):
            ann = get('edge_padded_annotation')
            ann[key] += 1
            with self.assertRaises(ValueError):
                check_store(a,mem,'padded',ann)
