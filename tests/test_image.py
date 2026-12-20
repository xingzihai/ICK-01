import unittest
import zlib
import numpy as np
from ick.image import ENTRY, HEADER, compile_image, load_image
from ick.quant import activations, pack_weights, project, scales, unpack_weights
from ick.runtime import Slots


def single(i=1):
    return compile_image(i,[('q',np.full((2,128),i,dtype=np.float32))])


def repair(b):
    n = HEADER.size
    b[n-4:n] = zlib.crc32(b[n:],zlib.crc32(b[:n-4])).to_bytes(4,'little')
    return bytes(b)


class NumericalTests(unittest.TestCase):
    def test_exact_record(self):
        x = np.tile([-7,-1,0,7]*32,(2,1)).astype('f4')
        w = pack_weights(x)
        self.assertEqual(w[0].tobytes(),b'\xf9\x70'*32+b'\0\x3c')
        self.assertEqual(w.shape,(2,1,66))
        np.testing.assert_array_equal(unpack_weights(w)[:,0],x)
        w[0,0,0]=0x88
        self.assertEqual(unpack_weights(w)[0,0,0],-8)

    def test_round_to_even(self):
        x = np.zeros((1,128))
        x[0,:5] = [7,.5,1.5,-.5,-1.5]
        np.testing.assert_array_equal(unpack_weights(pack_weights(x))[0,0,:5],[7,0,2,0,-2])

    def test_empty_magnitude(self):
        x = np.zeros((1,128))
        w = pack_weights(x)
        self.assertEqual(scales(w).item(),1.)
        self.assertEqual(project(w,x).item(),0.)
        self.assertGreater(scales(pack_weights(x+1.e-17)).item(),0.)

    def test_reference(self):
        rng = np.random.default_rng(52)
        w = pack_weights(rng.normal(size=(7,512)))
        x = rng.normal(size=(4,512))
        a,s = activations(x)
        deq = unpack_weights(w).astype('f8')*scales(w)[...,None]
        golden = (a.astype('f8')*s[:,None]) @ deq.reshape(7,512).T
        np.testing.assert_allclose(project(w,x),golden,atol=2e-5,rtol=1e-6)

    def test_reject_invalid(self):
        for x in [np.zeros((1,127)),np.zeros(128),np.full((1,128),np.nan),
                  np.full((1,128),1e10),np.zeros((0,128))]:
            with self.assertRaises(ValueError):
                pack_weights(x)
        with self.assertRaises(ValueError):
            project(pack_weights(np.ones((1,128))),np.zeros((5,128)))


class Deployment(unittest.TestCase):
    def test_corruption(self):
        good = single()
        for loc in (0,19,32,-1):
            bad = bytearray(good)
            bad[loc] ^= 1
            with self.assertRaises(ValueError):
                load_image(bytes(bad))
        for bad in (b'',good[:31],good[:-1],good+b'x'):
            with self.assertRaises(ValueError):
                load_image(bad)

    def test_semantics_even_with_crc(self):
        for pos,payload in [(HEADER.size+64,b'\0'*4),(-2,b'\0\x7c'),(-2,b'\0\0')]:
            b = bytearray(single())
            if pos<0:
                pos += len(b)
            b[pos:pos+len(payload)]=payload
            with self.assertRaises(ValueError):
                load_image(repair(b))
        x = np.ones((1,128))
        for names in [[],['q','q'],[''],['bad/path'],['A'*64]]:
            with self.assertRaises(ValueError):
                compile_image(1,[(name,x) for name in names])

    def test_immutable(self):
        with self.assertRaises(TypeError):
            load_image(bytearray(single()))
        loaded = load_image(single())
        with self.assertRaises(ValueError):
            loaded.matrices['q'][0,0,0]=12
        with self.assertRaises(TypeError):
            loaded.matrices['x']=None

    def test_switch(self):
        slots = Slots(len(single()))
        with self.assertRaises(RuntimeError),slots.pin():
            pass
        with self.assertRaises(ValueError):
            slots.stage(single()+b'x')
        self.assertEqual(slots.switch(slots.stage(single())),1)
        with slots.pin(1) as (first,_):
            slots.stage(single(2))
            with self.assertRaises(RuntimeError):
                slots.switch(2)
            with self.assertRaises(ValueError):
                slots.stage(single(3)[:-1])
        with self.assertRaises(ValueError):
            slots.switch(3)
        self.assertEqual(slots.switch(2),2)
        with self.assertRaises(ValueError),slots.pin(1):
            pass
        with self.assertRaises(ValueError):
            slots.stage(single(2))
        with self.assertRaises(IndexError),slots.pin(2):
            raise IndexError
        self.assertEqual(slots.switch(1),3)
        with slots.pin(3) as (rollback,_):
            self.assertIs(first,rollback)
        with self.assertRaises(ValueError),slots.pin(1):
            pass
