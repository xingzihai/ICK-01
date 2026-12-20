"""Projection fixture contract. No model, package or PyTorch installation required."""
from hashlib import sha256
import unittest

import numpy as np

from ick.w6 import pack6
from tools.projection_fixtures import CASES, Case, evaluate, records_for_case, summarize


class ProjectionFixtures(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        rng = np.random.default_rng(624)
        cls.w = rng.normal(size=(32, 12288)).astype('f4')
        cls.x = rng.normal(size=(4, 12288)).astype('f4')
        cls.packed = pack6(cls.w)[0]
        cls.case = Case(17, 'down_proj', 16, 8, 8, 8192)

    def test_cases(self):
        self.assertEqual(len(CASES), 24)
        self.assertEqual(len(set(CASES)), 24)
        self.assertEqual([c.row for c in CASES[:4]], [0, 0, 720, 720])
        self.assertEqual([c.position for c in CASES[:4]], [None, 15, 0, 15])
        self.assertEqual({(c.layer, c.projection) for c in CASES[4:22]},
                         {(layer, f'{p}_proj') for layer in (0, 17, 35)
                          for p in ('q', 'k', 'v', 'o', 'gate', 'up')})
        self.assertEqual([c.k_offset for c in CASES[22:]], [0, 8192])
        self.assertEqual(CASES[22].tensor, CASES[23].tensor)

    def test_last_window_and_fp32_bytes(self):
        records = records_for_case(self.packed, self.case)
        np.testing.assert_array_equal(records, self.packed[16:, 64:])
        w, x = self.w[16:, 8192:], self.x[:, 8192:]
        data, y = evaluate(w, x, records)
        np.testing.assert_allclose(data['ref'], x.astype('f8') @ w.astype('f8').T, rtol=1e-12)
        # Independent integer matrix products and explicit left-to-right FP32 reduction.
        expected = np.zeros((4, 16), dtype='<f4')
        for g in range(32):
            dot = data['a'][:, g].astype('i8') @ data['q'][:, g].astype('i8').T
            expected += (dot.astype('f4') * data['s'][:, g].astype('f4')) * data['t'][:, g, None]
        arrays, report = summarize([(data, y)] * len(CASES))
        self.assertEqual(report['cases'][0]['output_fp32_sha256'], sha256(expected.tobytes()).hexdigest())
        self.assertEqual(report['output_fp32_sha256'], sha256(expected.tobytes() * 24).hexdigest())
        for key, shape, dtype in [('q', (24,16,32,128), 'i1'), ('s', (24,16,32), '<f2'),
                                  ('a', (24,4,32,128), 'i1'), ('t', (24,4,32), '<f4'),
                                  ('ref', (24,4,16), '<f8')]:
            self.assertEqual(arrays[key].shape, shape)
            self.assertEqual(arrays[key].dtype, dtype)
            self.assertTrue(arrays[key].flags.c_contiguous)

    def test_invalid_windows_and_corruption(self):
        for start in (-128, 1, 8320):
            with self.assertRaises(ValueError):
                records_for_case(self.packed, self.case._replace(k_offset=start))
        for offset, reason in [(0, 'codes'), (95, 'codes'), (96, 'scales')]:
            records = records_for_case(self.packed, self.case)
            records[-1, -1, offset] ^= 1
            with self.assertRaisesRegex(ValueError, reason):
                evaluate(self.w[16:, 8192:], self.x[:, 8192:], records)
