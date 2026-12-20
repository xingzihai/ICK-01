"""Offline audit and optional independent tiny-grid solve."""
from importlib.util import find_spec
from tempfile import TemporaryDirectory
from pathlib import Path
import unittest
import numpy as np
from tools.silicon_power import parse_spice,solve,verify_power_grid,pre


class GridTest(unittest.TestCase):
    def test_source_binding(self):
        with TemporaryDirectory() as folder:
            p=Path(folder)/'net.sp'
            p.write_text('R0 Node_metal7_2000_1000 term R=10\nI0 term 0 DC 0.02\n'
                         'V0 Node_metal7_2000_1000 0 DC 1.100000\n')
            parse_spice(p,'VDD',[(2000,1000)])
            with self.assertRaises(ValueError):
                parse_spice(p,'VDD',[(3500,1000)])
            with self.assertRaises(ValueError):
                parse_spice(p,'VSS',[(2000,1000)])
            with self.assertRaises(ValueError):
                parse_spice(p,'VDD',[(2000,1000),(2010,1000)])

    @unittest.skipUnless(find_spec('scipy'),'optional sparse solver')
    def test_kcl_and_island(self):
        a,b,r,src = map(np.asarray,([0,1],[2,2],[3.,6.],[0,1]))
        loads = np.array([[0.],[0.],[.03]])
        v,amps,feed,_,loss=solve(3,a,b,r,src,loads)
        self.assertAlmostEqual(v[2,0],.06)
        np.testing.assert_allclose(feed[:,0],[.02,.01])
        np.testing.assert_allclose(amps[:,0],feed[:,0])
        self.assertAlmostEqual(loss[0],.0018)
        with self.assertRaises(ValueError):
            solve(4,a,b,r,src,np.vstack([loads,[[.01]]]))

    def test_offline_and_tamper(self):
        r=pre._read('silicon_power')
        self.assertTrue(verify_power_grid(r))
        p=r['designs']['trim']['plans']['2x5']
        p['rails']['VDD']['profiles']['fill50']['source_mA'][0]+=1
        with self.assertRaises(ValueError):
            verify_power_grid(r)


if __name__=='__main__':
    unittest.main()
