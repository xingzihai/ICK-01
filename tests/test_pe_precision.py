"""NumPy-only checks for microbenchmark quantizers, reductions and pairing."""
import unittest
import numpy as np

from ick.quant import pack_weights, project
from ick.w6 import pack6, project6
from tools.pe_precision import (B, N, K, activation_codes, aggregate, experiment,
                                matmul, relative_errors, weight_codes)


class Precision(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        rng = np.random.default_rng(127)
        cls.w = rng.normal(size=(N,K)).astype('f4')
        cls.x = rng.normal(size=(B,K)).astype('f4')

    def test_native_w4_and_w6(self):
        w,x = self.w,self.x
        calc4 = matmul(activation_codes(x,'row'),weight_codes(w,4))
        calc6 = matmul(activation_codes(x,'g128'),weight_codes(w,6))
        np.testing.assert_array_equal(calc4,project(pack_weights(w),x))
        np.testing.assert_array_equal(calc6,project6(pack6(w)[0],x))
        q,scale = activation_codes(x,'g128half')
        self.assertEqual(scale.shape,(4,32))
        np.testing.assert_array_equal(scale,scale.astype('f2').astype('f4'))
        np.testing.assert_array_equal(q,np.rint(x.reshape(4,-1,128)/scale[...,None]).clip(-127,127))

    def test_signed_fit(self):
        for bits in (4,6):
            limit = 1 << (bits-1)
            w = self.w.copy()
            w[0,:128] = 0
            w[1,:128] = np.tile([-limit,limit-1],64)
            q,scale = weight_codes(w,bits,True)
            self.assertEqual(q[1,0,0],-limit)
            self.assertTrue(np.all(q>=-limit) and np.all(q<limit))
            self.assertTrue(np.all(scale>0))
            def mse(fitted):
                codes, s = weight_codes(w,bits,fitted)
                return ((codes*s[...,None]-w.reshape(N,-1,128))**2).sum(-1,dtype='f8')
            self.assertTrue(np.all(mse(True)<=mse(False)))

    def test_pairing(self):
        e,norm = experiment(self.x,self.w,with_norm=True)
        self.assertEqual(len(e),27)
        stats = aggregate(e,norm)
        self.assertEqual(stats['tiles'],1)
        self.assertAlmostEqual(stats['errors']['w6_g128']['pooled'],e['w6_g128'][0])
        for key, row in stats['paired'].items():
            a,b = key.split('_to_')
            self.assertEqual(row['improved']+row['unchanged']+row['worsened'],1)
            self.assertEqual(row['mean_delta'],e[b][0]-e[a][0])

    def test_tiling(self):
        ref = np.ones((B*2,N*2))
        y = ref.copy()
        y[B:,N:] = 3
        y[:B,:N] = 2
        np.testing.assert_array_equal(relative_errors(y,ref),[1,0,0,2])
        with self.assertRaises(ValueError):
            activation_codes(ref,'g128half')
        with self.assertRaises(ValueError):
            relative_errors(y,y*0)
        with self.assertRaises(ValueError):
            relative_errors(y[:1],ref[:1])
