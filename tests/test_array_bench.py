"""Independent record, byte-order and tail checks for the resident cluster."""
from pathlib import Path
import tempfile
import unittest

import numpy as np
from ick.w6 import unpack6
from tools.array_bench import dataset, packets, reference, validate
from tools.array_layout import stripe, unstripe
from tools.array_multicast import prefill


class ArrayBenchTest(unittest.TestCase):
    def test_stripe_each_lane_against_original_decoder(self):
        gen=np.random.default_rng(42)
        for n in (1,24,64):
            tiles=gen.integers(0,256,(n,16,32,98),dtype=np.uint8)
            wire=stripe(tiles)
            self.assertEqual(wire.shape,(512,(n*98+63)//64*64))
            self.assertTrue(np.array_equal(tiles,unstripe(wire,n)))
            for i in range(n):
                values,_=unpack6(tiles[i])
                for j in (0,31,32,257,511):
                    chunk=wire[j,i*98:(i+1)*98]
                    codes=int.from_bytes(chunk[:96].tobytes(),'little')
                    self.assertEqual(chunk[96:].tobytes(),tiles[i,j//32,j%32,96:].tobytes())
                    raw=[((codes>>(6*k))&63)-64*int(bool(codes & (32<<(6*k)))) for k in range(128)]
                    self.assertEqual(raw,values[j//32,j%32].tolist())
            if n!=64:
                wire[0,-1]=128
                with self.assertRaises(ValueError):
                    unstripe(wire,n)
        with self.assertRaises(ValueError):
            stripe(tiles[:,:15])

    def test_packet_layout_and_reuse_rejection(self):
        q,s,a,t,y=dataset(None)
        with tempfile.TemporaryDirectory() as folder:
            p=Path(folder)
            packets(p,q,s,a,t,y)
            w=(p/'weights.hex').read_text().splitlines()
            x=(p/'activations.hex').read_text().splitlines()
            out=(p/'expected.hex').read_text().splitlines()
            self.assertEqual((len(w),len(x),len(out)),(16384,4096,256))
            for b,g,wave,row in [(0,0,0,0),(3,31,3,15),(1,5,2,7)]:
                iw=4096*b+row*256+8*g
                self.assertEqual(bytes.fromhex(w[iw][:4])[::-1],s[b,row,g].tobytes())
                self.assertEqual(int(w[iw+7][-24:],16)>>90,int(q[b,row,g,127])&63)
                ix=1024*b+wave*256+8*g
                for lane in range(8):
                    pos=8*wave+lane
                    first=bytes.fromhex(x[ix])[::-1]
                    self.assertEqual(first[lane*16:lane*16+16],a[b,pos,g,:16].tobytes())
                    self.assertEqual(first[128+lane*4:132+lane*4],t[b,pos,g].tobytes())
                    yy=bytes.fromhex(out[b*64+wave*16+row])[::-1]
                    self.assertEqual(yy[4*lane:4*lane+4],y[b,pos,row].tobytes())
        a[1,31,31,127]^=1
        with self.assertRaises(ValueError):
            reference(q,s,a,t)
        a[1]=a[0]
        q[2,15,31,127]=32
        with self.assertRaises(ValueError):
            reference(q,s,a,t)

    def test_output_scoreboard_rejects_stale_and_masked_data(self):
        y=np.zeros((4,32,16),'<f4')
        log='JOB 0 0 9 0 8245 4107 0 4096 8192\nJOB 1 1 9 0 8245 4107 0 0 8192'
        rows=[f'{job} {i} {"01" if i>=16 else "ff"} {"0"*64}' for job in range(2) for i in range(32)]
        self.assertEqual(validate(log,'\n'.join(rows),y,True)['outputs_checked'],288)
        for bad in [rows[:-1],rows+rows[:1],rows[1:],rows[::-1]]:
            with self.assertRaises(ValueError):
                validate(log,'\n'.join(bad),y,True)
        rows[-1]=rows[-1].replace('01 ','03 ')
        with self.assertRaises(ValueError):
            validate(log,'\n'.join(rows),y,True)
        rows[-1]='1 31 01 1'+'0'*63
        with self.assertRaises(ValueError):
            validate(log,'\n'.join(rows),y,True)

    def test_broadcast_critical_margin(self):
        best=prefill()
        slower=prefill(w_cycles=16485)
        self.assertEqual(best['weight_source_B'],5794324480)
        self.assertEqual(best['activation_source_B'],934315008)
        self.assertEqual(best['weight_fill_B'],170647773184)
        self.assertGreater(slower['modeled_ms'],best['modeled_ms'])
        self.assertGreater(prefill(drain_B=16)['modeled_ms'],best['modeled_ms'])
        with self.assertRaises(ValueError):
            prefill(w_cycles=4096)
