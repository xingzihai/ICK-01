"""Small positive and deliberately corrupted examples for the buffer checker."""
from copy import deepcopy
import unittest

from tools.array_buffer import canonical, rewrite


def small():
    # Ten memory loads on one internal net, two direct data connections per
    # primary input. Identifier numbers are local to this synthetic circuit.
    top=dict(ports={'clk':dict(direction='input',bits=[2]),
                    'd':dict(direction='input',bits=[3,4]),
                    'y':dict(direction='output',bits=[6])},
             netnames={'ids':dict(bits=list(range(2,17)))},cells={})
    top['cells']['logic']=dict(type='INV_X1',parameters={},
        port_directions={'A':'input','ZN':'output'},connections={'A':[3],'ZN':[5]})
    for i in range(10):
        top['cells'][f'mem{i}']=dict(type='fakeram45_test',parameters={},
            port_directions={'wd_in':'input','clk':'input','addr_in':'input','rd_out':'output'},
            connections={'wd_in':[3+i%2],'clk':[2],'addr_in':[5],'rd_out':[6+i]})
    report={'runs':[dict(max_capacitance=dict(drivers=[dict(driver='logic/ZN',cell='INV_X1')]),
                         slew_nets=[])]}
    return top,report


class BufferGraph(unittest.TestCase):
    def setUp(self):
        self.before,report=small()
        self.after=deepcopy(self.before)
        self.added,self.stats=rewrite(self.after,report)

    def test_identity_and_bounded_fanout(self):
        self.assertEqual(canonical(self.before,set()),canonical(self.after,self.added))
        self.assertEqual(self.stats['primary_write_nets'],2)
        self.assertEqual(self.stats['fanout_histogram'],{2:1,5:2,8:1})

    def test_pin_swap_and_top_output_change_are_visible(self):
        before=canonical(self.before,set())
        self.after['ports']['y']['bits']=[7]
        self.assertNotEqual(before,canonical(self.after,self.added))
        self.after['ports']['y']['bits']=[6]
        a,b=(self.after['cells'][n]['connections'] for n in ('mem0','mem1'))
        a['wd_in'],b['wd_in']=b['wd_in'],a['wd_in']
        self.assertNotEqual(before,canonical(self.after,self.added))

    def test_new_inverter_and_clock_buffer_are_rejected(self):
        item=self.after['cells'][min(self.added)]
        kind=item['type']
        item['type']='INV_X1'
        with self.assertRaises(ValueError):
            canonical(self.after,self.added)
        item['type']=kind
        self.after['cells']['mem0']['connections']['clk']=item['connections']['Z']
        with self.assertRaises(ValueError):
            canonical(self.after,self.added)


if __name__=='__main__':
    unittest.main()
