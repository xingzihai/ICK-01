"""RC accounting checks using tiny synthetic SPEF and stored evidence only."""
import json
import unittest
import numpy as np
from tools.edge_rc_energy import (CONVERSION,OUT,elmore,pair_counts,parse_spef,
                                  verify_rc_energy,wire_energy)


MINI = '''*C_UNIT 1 PF
*R_UNIT 1 OHM
*DESIGN_FLOW "PIN_CAP NONE"
*NAME_MAP
*1 a_0
*2 b0_1
*3 u_b0_0
*4 u_q0_1
*PORTS
a_0 I
*D_NET *1 0.007
*CONN
*P a_0 I
*I *3:A1 I *D AND2_X4
*CAP
1 a_0 0.001
2 *3:A1 0.002
3 *3:A1 *4:A 0.004
*RES
1 *3:A1 a_0 10
*END
*D_NET *2 0.004
*CONN
*I *4:A I *D BUF_X1
*I *3:ZN O *D AND2_X4
*CAP
1 *3:ZN 0
2 *4:A 0
3 *4:A *3:A1 0.004
*RES
1 *3:ZN *4:A 5
*END
'''


class RoutedEnergy(unittest.TestCase):
    def test_mirrored_entries_and_elmore(self):
        nets,pairs,n = parse_spef(MINI)
        self.assertEqual(n,1)
        self.assertEqual(pairs,{('a_0','b0_1'):4.})
        self.assertEqual(nets['a_0']['ground'],3.)
        cap,tau = elmore(nets['a_0'],{'b0_0':2})
        self.assertEqual(cap,9.)
        self.assertAlmostEqual(tau['b0_0'],10*(2+4+2)*1e-6)

    def test_bad_pairs_units_and_trees(self):
        for bad in (MINI.replace('*C_UNIT 1 PF','*C_UNIT 1 FF'),
                    MINI.replace('3 *4:A *3:A1 0.004',''),
                    MINI.replace('3 *4:A *3:A1 0.004','3 *4:A *3:A1 0.005'),
                    MINI.replace('0.007','0.008')):
            with self.assertRaises(ValueError):
                parse_spef(bad)
        nets,_,_ = parse_spef(MINI)
        nets['a_0']['edges'].clear()
        with self.assertRaises(ValueError):
            elmore(nets['a_0'],{'b0_0':2})

    def test_signed_pair_activity(self):
        nets,pairs,_ = parse_spef(MINI)
        for sign,expected in ((1,0),(-1,16),(0,4)):
            s = np.zeros((1,16),dtype='i1')
            s[0,:2] = [1,sign]
            cost = wire_energy(nets,pairs,pair_counts(s),255)
            self.assertAlmostEqual(cost['aligned_nJ']/CONVERSION/16,3+expected)
            self.assertAlmostEqual(cost['separate_nJ']/CONVERSION/16,3+4*(1+abs(sign)))
            held = wire_energy(nets,pairs,pair_counts(s),240)
            self.assertAlmostEqual(held['aligned_nJ']/CONVERSION/16,3+4)

    def test_offline_and_inconsistent_energy(self):
        evidence = json.loads((OUT/'edge_rc_energy.json').read_text())
        self.assertTrue(verify_rc_energy(evidence))
        evidence['traces'][1]['masks']['03']['wire']['opposite_separated_nJ'] += .1
        with self.assertRaises(ValueError):
            verify_rc_energy(evidence)


if __name__=='__main__':
    unittest.main()
