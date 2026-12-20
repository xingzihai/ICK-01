"""Incremental pad-chain accounting, requiring no generated hardware or model."""
import unittest
import numpy as np
from tools.edge_padding_energy import (CV, _read, _windows, chain, transitions,
                                       verify_padding_energy)


class PaddingTests(unittest.TestCase):
    def test_chain_slew_and_final_load(self):
        calls = []
        def arc(slew,cap,edge):
            calls.append((slew,cap,edge))
            return .01,slew*2,cap*3
        internal,pins,wires,delay = chain(arc,3,'rise',.01,2,8,1)
        self.assertEqual(calls,[(.01,3,'rise'),(.02,3,'rise'),(.04,9,'rise')])
        self.assertAlmostEqual(internal,(3+3+9)*3)
        self.assertAlmostEqual(pins,6*CV)
        self.assertAlmostEqual(wires,3*CV)
        self.assertAlmostEqual(delay,.03)
        with self.assertRaises(ValueError):
            chain(arc,0,'fall',.01,1,2,0)

    def test_hold_and_random_activity(self):
        bits = np.array([[0.,1.,.5],[0.,1.,.5],[1.,0.,.5]])
        events = transitions(bits,np.array([0.,1.,.5]))
        np.testing.assert_allclose(events,[[1,0,.75],[0,1,.75]])
        with self.assertRaises(ValueError):
            transitions(bits,np.array([0.,1.,2.]))

    def test_one_scale_lane_and_wave_boundary(self):
        held = np.zeros((1024,1280),dtype='u1')
        held[:,1024] = 1
        held[255:257,31] = 1
        packet = list(_windows(held,'packet_zero'))
        stable = list(_windows(held,'hold_scale'))
        self.assertEqual(packet[0][0][:,1024].tolist(),[32,32])
        self.assertEqual(stable[0][0][:,1024].tolist(),[1,0])
        self.assertEqual(stable[1][0][:,1024].tolist(),[0,0])
        self.assertEqual(packet[0][0][:,31].tolist(),[1,0])
        self.assertEqual(packet[1][0][:,31].tolist(),[0,1])

    def test_offline_and_parameter_changes(self):
        d = _read('edge_padding_energy')
        self.assertTrue(verify_padding_energy(d))
        d['transform']['depths']['a_scale'] = 15
        with self.assertRaises(ValueError):
            verify_padding_energy(d)
        d['transform']['depths']['a_scale'] = 16
        d['scenarios'][0]['profiles']['packet_zero'][0]['ports'][0]['pin_nJ'] += .1
        with self.assertRaises(ValueError):
            verify_padding_energy(d)


if __name__=='__main__':
    unittest.main()
