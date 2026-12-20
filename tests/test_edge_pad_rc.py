"""No physical artifacts or EDA installation needed."""
import unittest
from tools.edge_pad_rc import pre, verify_pad_rc, _network
from unittest.mock import patch


class RoutedPaddingTest(unittest.TestCase):
    def test_one_wire_and_static_coupling(self):
        spef = '''*DESIGN_FLOW "PIN_CAP NONE"
*C_UNIT 1 PF
*R_UNIT 1 OHM
*NAME_MAP
*1 a_data[0]
*2 delay_a_data_0_0
*PORTS
*D_NET *1 0.004
*CONN
*P a_data[0] I
*I *2:A I *D CLKBUF_X1
*CAP
1 a_data[0] 0.001
2 *2:A 0.001
3 *2:A *4:B 0.002
*RES
1 a_data[0] *2:A 100
*END
'''
        cells = {'delay_a_data_0_0':'CLKBUF_X1'}
        with patch('tools.edge_pad_rc.BUS',[('a_data',0)]),patch('tools.edge_pad_rc.DEPTH',0):
            nets = _network(spef,cells,lambda c,p:1.)
            lo,hi = nets['a_data',0,-1]
            self.assertEqual(lo[:2],(2.,3.))
            self.assertEqual(hi[:2],(4.,5.))
            self.assertAlmostEqual(lo[2],.0002)
            self.assertAlmostEqual(hi[2],.0004)
            with self.assertRaises(ValueError):
                _network(spef.replace('0.004','0.005'),cells,lambda c,p:1.)

    def test_mixed_chain_depths(self):
        r = pre._read('edge_trim_rc')
        self.assertTrue(verify_pad_rc(r))
        self.assertEqual(r['depth_histogram'],{'12':901,'13':117,'14':262})
        r['depth_histogram']['13'] -= 1
        r['depth_histogram']['12'] += 1
        with self.assertRaises(ValueError):
            verify_pad_rc(r)

    def test_offline_and_double_count(self):
        r = pre._read('edge_pad_rc')
        self.assertTrue(verify_pad_rc(r))
        row = r['cases'][1]['profiles']['packet_zero'][0]
        row['dynamic_nJ'] += row['final_wire_nJ']
        with self.assertRaises(ValueError):
            verify_pad_rc(r)


if __name__=='__main__':
    unittest.main()
