"""Failure cases and independent arithmetic for shared storage decisions."""
import unittest
import numpy as np
from tools.shared_bench import validate
from tools.shared_budget import FIELDS,window_nJ,utilization
from tools.shared_corridor import minimum_height,layout
from tools.shared_energy import select,tree_cost
from tools.shared_schedule import drain,replay,prefill_summary,sink_study
from tools.shared_route import channels,allocate


class SharedIntegration(unittest.TestCase):
    def test_independent_receivers(self):
        self.assertEqual(drain(255,[255],[1024]+[0]*7),[1040]+[16]*7)
        self.assertEqual(drain(5,[1,4],[0]*8),[31,0,32,0,0,0,0,0])
        with self.assertRaises(ValueError):
            drain(255,[1,2],[0]*8)
        r=sink_study()
        self.assertEqual([i['cycles'] for i in r if i['ports']==8],[16493,17517])

    def test_unchanged_traffic_boundary(self):
        old,new=replay(1,0,8),replay(8,1)
        self.assertEqual(old['activation_source_B'],new['activation_source_B'])
        self.assertEqual(old['activation_fill_B'],8*new['activation_fill_B'])
        self.assertEqual(old['external_B'],new['external_B'])
        self.assertEqual(old['cycles'],9465910)
        self.assertLess(new['cycles'],replay(8,1,bandwidth_pct=90)['cycles'])
        self.assertEqual(prefill_summary(1,0)['activation_fill_B'],8*prefill_summary(8,1)['activation_fill_B'])

    def test_minimum_guardband(self):
        h=minimum_height()
        self.assertGreaterEqual(len(channels(25,height_um=h))*.95,1280)
        self.assertLess(len(channels(25,height_um=h-1.4))*.95,1280)
        order=allocate(1280,25,height_um=h)
        order[-1]=order[0]
        with self.assertRaises(ValueError):
            layout(8,'BUF_X2',320,h,order,25)

    def test_units(self):
        for k,expected in zip(FIELDS,[16.384,2.048,1.024,.128,70.052],strict=True):
            self.assertAlmostEqual(window_nJ({f:int(k==f) for f in FIELDS},17513),expected)
        with self.assertRaises(ValueError):
            window_nJ(dict.fromkeys(FIELDS,float('nan')),17513)

    def test_sparse_ungated_fabric(self):
        direct=dict(buffer='BUF_X4',spacing_um=528,
                    nominal=[dict(layer=0,extra_nJ=1000,buf_leak_nJ=17.513)])
        base=dict(nominal=[dict(layer=0,private_wire_nJ=640,common_projection_pin_nJ=160)])
        energy=dict(direct=[direct],selected={'8':base})
        rows=utilization(energy)
        self.assertIsNone(rows[0]['read_threshold_pJ'])
        self.assertEqual(rows[0]['extra_nJ'],1700)
        self.assertAlmostEqual(rows[3]['read_threshold_pJ'],1400000/(3*16384))
        self.assertEqual(rows[-1]['extra_nJ'],1000)
        self.assertAlmostEqual(utilization(energy,held_cycles=1024)[-1]['extra_nJ'],1001.024)
        with self.assertRaises(ValueError):
            utilization(energy,held_cycles=-1)

    def test_unsafe_candidate_never_wins(self):
        row=dict(passes_both_rc=True,nominal=[dict(extra_nJ=33)],area_sum_um2=10)
        cheap=dict(row,passes_both_rc=False,nominal=[dict(extra_nJ=0)])
        self.assertIs(select([row,cheap]),row)
        with self.assertRaises(ValueError):
            select([cheap])
        with self.assertRaises(ValueError):
            tree_cost({'root':[dict(dst='q0',r_ohm=1,c_ff=30)],'unused':[]},None,1,'code',1)

    def test_scoreboard_rejects_duplicates_and_bad_mask(self):
        y=np.zeros((8,32,16),'<f4')
        log='DONE 0 9 3 2 10936 5466 5484 5486 8192 0 2688 0 0'
        entries=[f'0 {i} {k} {"ff" if k<16 else "01"} {"0"*64}' for i in (0,1) for k in range(32)]
        def test(rows):
            return validate(log,'\n'.join(rows),y,2,1,False,True)
        self.assertEqual(test(entries)['matched_outputs'],288)
        for broken in [entries[:-1],entries+[entries[0]],entries[:-1]+[entries[-1].replace('01 ','02 ')]]:
            with self.assertRaises(ValueError):
                test(broken)
