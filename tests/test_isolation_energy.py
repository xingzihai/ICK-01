"""Offline tests for activation isolation accounting. No model, EDA, or Liberty required."""
import json
import unittest
import numpy as np
from tools.isolation_energy import (AND, CV, OUT, WIDTH, _case, spine, vectors,
                                    verify_isolation, wings)


class IsolationEnergyTest(unittest.TestCase):
    def test_command_boundaries_and_padding(self):
        a = np.zeros((32,32,128),'i1')
        t = np.ones((32,32),'<f4')
        a[0,0,0] = 1
        a[1,31,127] = -128
        t[1,31] = 2.
        one = vectors(a,t,1)
        self.assertEqual(one.shape,(4,WIDTH))
        self.assertEqual(one[:,0].tolist(),[15,16,1,0])
        self.assertEqual(one[0].sum(),15)
        self.assertEqual(one[1].sum(),16)
        two = vectors(a,t,2)
        self.assertEqual(two[:,255].tolist(),[16,15,0,1])
        self.assertEqual(two[:,1024+32+30].tolist(),[16,15,0,1])
        self.assertEqual(two[:,1024+32+23].tolist(),[15,16,1,0])
        self.assertEqual(two[0,1024:].sum(),16+7*15)
        self.assertTrue(np.array_equal(two[0]-two[1],two[3]-two[2]))
        with self.assertRaises(ValueError):
            vectors(a,t,33)

    def test_spine_cap_and_delay(self):
        # Five sinks, one at center, 1 µm per segment. The Elmore path
        # crosses two sections that respectively see two and one sinks.
        for f in (1,2):
            cap,tau = spine(5,5,2,f)
            self.assertAlmostEqual(cap,10+4*.114168*f)
            self.assertAlmostEqual(tau,1.5*f*(6+2*.114168*f)*1e-6)
            cap,tau = spine(2,2,2,f,metal8=True)
            self.assertAlmostEqual(cap,4+.0945346*f)
            self.assertAlmostEqual(tau,.187501*f*.5*(2+.25*.0945346*f)*1e-6)

    def test_mask_validity(self):
        self.assertEqual(wings(1),wings(15))
        self.assertEqual(wings(17),wings(255))
        self.assertEqual(wings(240),(False,True))
        for bad in (0,-1,256):
            with self.assertRaises(ValueError):
                wings(bad)

    def test_held_high_and_low_consumption(self):
        # Two kinds of bits. Bit 0 is high at command boundaries and consumes
        # only A2 events. Bit 1 toggles twice and consumes only A1 events.
        events = np.zeros((4,WIDTH),dtype=int)
        events[2:,0] = 1
        events[:2,1] = 1
        terms = {k:np.zeros((2,2,WIDTH,5)) for k in ('direct','isolated','enable')}
        terms['direct'][:,:,1,0] = 100
        terms['isolated'][:,:,1,0] = 100
        terms['isolated'][:,:,1,AND] = 1
        terms['enable'][:,0,:,AND] = 7
        terms['enable'][:,1,:,AND] = 13
        area = dict(direct_per_cycle_nJ=0.,extra_per_cycle_nJ=0.,
                    extra_leak_nW=0.,upper_extra_leak_nW=0.)
        ctrl = {k:dict(external_fJ=4.,internal_fJ=3.) for k in ('rise','fall')}
        model = (terms,dict(direct=CV,isolated=CV),{})
        r = _case(events,8,0,model,ctrl,area,[1.]*WIDTH,1)
        self.assertAlmostEqual(r['direct_nJ']*1e6,400+2*CV)
        masks = r['masks']
        self.assertAlmostEqual(masks['0f>f0']['switch_nJ']*1e6,7+13+2*(4+3))
        self.assertAlmostEqual(masks['ff>0f']['switch_nJ']*1e6,13+4+3)
        self.assertAlmostEqual(masks['0f>ff']['switch_nJ']*1e6,7+4+3)
        self.assertAlmostEqual(masks['ff>ff']['saving_nJ']*1e6,-4)
        self.assertAlmostEqual(masks['0f>0f']['saving_nJ']*1e6,198)
        self.assertAlmostEqual(masks['0f>0f']['saving_high_hidden_nJ']*1e6,196)
        self.assertEqual(masks['01>01']['threshold_pJ'],None)
        self.assertEqual(masks['11>11']['avoided_reads'],4096)

    def test_evidence_and_mismatch(self):
        data = json.loads((OUT/'isolation_energy.json').read_text())
        self.assertTrue(verify_isolation(data))
        data['rc'][1]['cases'][-1]['masks']['0f>f0']['switch_nJ'] = 0.
        with self.assertRaises(ValueError):
            verify_isolation(data)


if __name__=='__main__':
    unittest.main()
