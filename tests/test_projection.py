import unittest
from pathlib import Path
import numpy as np
from tools.projection import packets, stress_data, reference, validate, check_results
from tools.projection_budget import schedule
from tools.pe_traffic import model_layout
from tools.projection_sta import parse
import tempfile


class ProjectionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data=stress_data()

    def test_packed_order(self):
        # Decode the payload as one integer, independent of the vector packer.
        words=packets(self.data)
        for i in range(265):
            raw=next(words)
            self.assertEqual(len(raw),188)
            w=int(raw,16)
            if i not in [0,7,8,255,256,264]:
                continue
            r,k=divmod(i,256)
            g,l=divmod(k,8)
            for j in range(16):
                bits=(w>>(6*j))&63
                self.assertEqual((bits^32)-32,int(self.data['q'][0,r,g,l*16+j]))
            for b in range(4):
                self.assertEqual((w>>(96+128*b))&((1<<128)-1),
                                 int.from_bytes(self.data['a'][0,b,g,l*16:l*16+16].tobytes(),'little'))
                self.assertEqual((w>>(624+32*b))&0xffffffff,
                                 self.data['t'][0,b,g].view('<u4') if l==0 else 0)
            self.assertEqual((w>>608)&65535,self.data['s'][0,r,g].view('<u2') if l==0 else 0)

    def test_edges(self):
        y=reference(self.data)
        self.assertTrue(np.isfinite(y).all())
        self.assertEqual(y[4,0,0],2**24)
        self.assertEqual(y[4,0,8],0)
        self.assertEqual(y[5,0,0].view('<u4'),32)
        self.assertEqual(y[5,0,12].view('<u4'),0x80000000)
        self.assertEqual(y[6,0,0],0.)
        self.assertEqual(y[6,1,0],2.**-22)

    def test_reject_bad_operands(self):
        for key,bad in [('q',-33),('q',32),('t',np.inf),('s',-0.),('s',np.nan),('t',-1.)]:
            x=self.data[key].copy()
            x.flat[0]=bad
            with self.assertRaises(ValueError):
                validate({**self.data,key:x})
        with self.assertRaises(ValueError):
            validate({**self.data,'q':self.data['q'][:1]})

    def test_result_bit_exact(self):
        with tempfile.TemporaryDirectory() as directory:
            d=Path(directory)
            y=np.zeros((1,4,16),dtype='<f4')
            trace=''.join(f'{i} '+32*'0'+'\n' for i in range(16))
            (d/'observed.txt').write_text(trace)
            check_results(d,'TILE 0 4121 4105 0 0',y)
            for log in ['TILE 0 4120 4105 0 0','TILE 0 4121 4110 0 0','']:
                with self.assertRaises(ValueError):
                    check_results(d,log,y)
            y[0,0,0]=np.float32(-0.)
            with self.assertRaises(ValueError):
                check_results(d,'TILE 0 4121 4105 0 0',y)

    def test_missing_constraints(self):
        for text in ['','DONE','Error: setup failed\nDONE','Warning: missed endpoint\nDONE']:
            with self.assertRaises(ValueError):
                parse(text)

    def test_projection_waves(self):
        layout=model_layout()
        self.assertEqual(sum(schedule(layout,1)),115480)
        self.assertEqual(schedule(layout,192),(576,50))
        self.assertLess(schedule(layout,192,256)[0],576*256)
        for n in [0,-1,1.5]:
            with self.assertRaises(ValueError):
                schedule(layout,n)
