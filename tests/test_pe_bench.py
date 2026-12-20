import unittest
import numpy as np
from tools.pe_bench import synthetic, validate, verify, vectors, reference, rescale
from tools.pe_layout import group_major
from tools.pe_synth import abc_metrics, generic_metrics


class PERegression(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data=synthetic()

    def test_signed_extremes_and_packing(self):
        checks=reference(self.data,2)
        self.assertEqual(int(checks[0,0,0]),524288)
        self.assertEqual(int(checks[1,0,0]),-520192)
        self.assertEqual(int(checks[0,1,0]),-507904)
        self.assertTrue(np.all(checks[:,2,0]==0))
        words=vectors(self.data).splitlines()
        self.assertEqual(len(words),16384)
        self.assertEqual(len(words[0]),156)
        self.assertEqual(words[1][:4],b'dead')
        first=int(words[8192],16)
        for i in range(16):
            self.assertEqual((first>>(6*i))&63,32)
            self.assertEqual((first>>(96+8*i))&255,128)
        self.assertEqual(first>>608,self.data['s'][1,0,0].view('<u2'))

    def test_invalid_inputs(self):
        bad = self.data['q'].copy()
        bad[0,0,0,0]=32
        for patch in (dict(q=bad),dict(s=self.data['s'].astype('f4')),
                      dict(t=np.zeros_like(self.data['t'])),dict(a=self.data['a'][:,1:])):
            with self.assertRaises(ValueError):
                validate({**self.data,**patch})

    def test_packets_and_reordering(self):
        rows=[]; groups=[]
        for p in range(4):
            dots=reference(self.data,p).astype('<i4')
            scale=self.data['s'][p//2].view('<u2')
            def packet(i,r,g):
                payload=dots[:,r,g].tobytes()[::-1].hex()
                return f'{p} {i} {scale[r,g]:04x} {payload}'
            rows.extend(packet(i,i//32,i%32) for i in range(512))
            groups.extend(packet(i,i%16,i//16) for i in range(512))
            self.assertEqual(rescale(dots,self.data['s'][p//2],self.data['t'][p]).shape,(4,16))
        self.assertEqual(verify(rows,self.data),verify(groups,self.data,True))
        for broken in (rows[:-1],groups,[rows[0][:-1]+'x']+rows[1:],
                       [rows[0][:-1]+str(1-int(rows[0][-1]=='1'))]+rows[1:]):
            with self.assertRaises(ValueError):
                verify(broken,self.data)

    def test_layout(self):
        data=np.random.default_rng(80).integers(0,256,(16,32,98),dtype='u1')
        g=group_major(data)
        self.assertEqual(g.nbytes,50176)
        self.assertTrue(g.flags.c_contiguous)
        np.testing.assert_array_equal(g.transpose(1,0,2),data)
        with self.assertRaises(ValueError):
            group_major(data[1:])

    def test_abstract_memory_and_logic(self):
        m=generic_metrics(dict(ff=dict(type='$_DFF_P_'),
                               ram=dict(type='$mem_v2',parameters=dict(WIDTH='100',SIZE='1000',
                                                                    RD_PORTS='1',WR_PORTS='1'))))
        self.assertEqual((m['ram_bits'],m['generic_logic_cells'],m['generic_ff']),(32,1,1))
        log="ABC: WireLoad = none Delay = 123.5 ps\nChip area for module 'pe': 598.25\n"
        self.assertEqual(abc_metrics(log)['logic_area_um2'],598.25)
        with self.assertRaises(ValueError):
            abc_metrics(log+'Area for cell type bad is unknown!')
