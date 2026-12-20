"""Regression guards for the three-level SG13G2 physical evidence."""
import json
from unittest import TestCase
from tools.pipe_report import OUT, check_mapped, check_flow, check_screen
from tools.pipe_bus import verify_bus
from tools.pipe_bench import verify_bench


def load(k):
    return json.loads((OUT/('pipe_'+k+'.json')).read_text())


class RegisteredArray(TestCase):
    def test_technology_and_partition_boundaries(self):
        flow=load('flow')
        mapped=load('map')
        check_mapped(mapped)
        check_flow(flow,mapped,load('congestion'))
        mapped['lane']['cells']['ick_projection']=1
        with self.assertRaises(ValueError):
            check_mapped(mapped)

    def test_all_corners_with_hierarchy_and_both_checks(self):
        pvt=load('flow')['partitions']['fabric']['pvt']
        check_screen(pvt)
        self.assertEqual(8,pvt['slow']['unconstrained']['by_driver']['child_tielo'])
        pvt['fast']['paths']['hold']['slack_ns']=0.01
        with self.assertRaises(ValueError):
            check_screen(pvt)

    def test_reject_false_static_exceptions(self):
        pvt=load('flow')['partitions']['lane']['pvt']
        pvt['slow']['unconstrained']['dynamic']=1
        with self.assertRaises(ValueError):
            check_screen(pvt)

    def test_broadcast_energy_varies_with_mask(self):
        r=load('bus')
        verify_bus(r)
        full,one=r['jobs'][0],r['jobs'][12]
        self.assertLess(full['new_nJ'],full['old_nJ'])
        self.assertGreater(one['new_nJ'],one['old_nJ'])
        r['flips']['0.8'][0]+=1
        with self.assertRaises(ValueError):
            verify_bus(r)

    def test_nonfinite_abort_closes_clocks(self):
        b=load('bench')
        verify_bench(b)
        b['array']['fault_idle'][0]['gated_edges']=1
        with self.assertRaises(ValueError):
            verify_bench(b)
