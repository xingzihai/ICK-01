import unittest
import numpy as np

from ick.quant import scales
from ick.w6 import pack6, two_pass, unpack6, project6, group_acts
from ick.image import compile_image,load_image
from explore import estimate, Case
from split_memory import evaluate


class SixBitTests(unittest.TestCase):
    def test_all_codes(self):
        for x in np.arange(-32,32,dtype='i1'):
            low,high = two_pass(np.array([x],dtype='i1'))
            self.assertTrue(-8<=low[0]<=7)
            self.assertTrue(-2<=high[0]<=2)
            self.assertEqual(int(x),int(low[0])+16*int(high[0]))

    def test_record_order(self):
        w = np.tile([-31,31,7,-8]*32,(2,2))
        compact,q,s = pack6(w)
        self.assertEqual(compact[0,0,0],0xf1)
        self.assertEqual(compact[0,0,1],0x87)
        self.assertEqual(compact[0,0,64],0xc6)
        self.assertEqual(compact[0,0,-2:].tobytes(),b'\0\x3c')
        arr,scale = unpack6(compact)
        np.testing.assert_array_equal(arr,q)
        np.testing.assert_array_equal(s,scale)
        np.testing.assert_array_equal(arr.reshape(2,256),w)
        with self.assertRaises(ValueError):
            scales(compact)

    def test_grouped_projection(self):
        rng = np.random.default_rng(4)
        w = rng.normal(size=(12,1024))
        x = rng.normal(size=(4,1024))
        a,s = group_acts(x)
        img = load_image(compile_image(9,[('q',w)],6))
        self.assertEqual(img.bits,6)
        rec = img.matrices['q']
        self.assertEqual(rec.nbytes,12*8*98)
        q,sw = unpack6(rec)
        golden = (a.astype('f8')*s[...,None]).reshape(4,-1) @ (q.astype('f8')*sw[...,None]).reshape(12,-1).T
        np.testing.assert_allclose(project6(rec,x),golden,rtol=1.e-6,atol=2.e-5)

    def test_cost(self):
        wide = estimate(Case(wbits=6,bus=256))
        self.assertEqual(wide['image_bytes'],6271412224)
        self.assertEqual(wide['step_bytes'],7021470464)
        self.assertGreater(wide['prompt_1k_compute_ms'],1900)
        self.assertTrue(wide['meets_mean_target'])
        self.assertFalse(estimate(Case(wbits=6,bus=192))['meets_mean_target'])
        self.assertEqual(evaluate(wbits=6)['min_staged_weight_gbs'],223)
