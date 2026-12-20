"""NumPy checks for consecutive-position fixtures, independent of model files."""
from hashlib import sha256
import unittest

import numpy as np

from ick.w6 import pack6
from tools.array_fixtures import CASES, evaluate, summarize


class ArrayFixtures(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        rng = np.random.default_rng(1732)
        cls.w = rng.normal(size=(4, 16, 4096)).astype('f4')
        cls.x = rng.normal(size=(2, 32, 4096)).astype('f4')
        cls.x[1, 31, -128:] = 0
        cls.tiles = [evaluate(w, cls.x[i // 2], pack6(w)[0]) for i, w in enumerate(cls.w)]

    def test_groups_and_layout(self):
        data, report = summarize(self.tiles)
        self.assertEqual([(c.layer, c.projection, c.row) for c in CASES], [
            (0, 'q_proj', 0), (0, 'q_proj', 16), (17, 'k_proj', 720), (17, 'v_proj', 288)])
        self.assertEqual([case['activation_group'] for case in report['cases']], [0, 0, 1, 1])
        self.assertEqual([group['blocks'] for group in report['activation_groups']], [[0, 1], [2, 3]])
        for k in ('a', 't'):
            self.assertEqual(data[k][0].tobytes(), data[k][1].tobytes())
            self.assertEqual(data[k][2].tobytes(), data[k][3].tobytes())
            self.assertNotEqual(data[k][0].tobytes(), data[k][2].tobytes())
        for key, shape, dtype in [('q', (4,16,32,128), 'i1'), ('s', (4,16,32), '<f2'),
                                  ('a', (4,32,32,128), 'i1'), ('t', (4,32,32), '<f4'),
                                  ('y', (4,32,16), '<f4'), ('ref', (4,32,16), '<f8')]:
            self.assertEqual(data[key].shape, shape)
            self.assertEqual(data[key].dtype, dtype)
            self.assertTrue(data[key].flags.c_contiguous)
        self.assertEqual(data['t'][2, 31, 31], 1.)

    def test_ordered_outputs(self):
        data, report = summarize(self.tiles)
        outputs = np.zeros((4, 32, 16), dtype='<f4')
        for i in range(4):
            for g in range(32):
                dot = data['a'][i, :, g].astype('i8') @ data['q'][i, :, g].astype('i8').T
                outputs[i] += (dot.astype('f4') * data['s'][i, :, g].astype('f4')) * data['t'][i, :, g, None]
            self.assertEqual(report['cases'][i]['output_fp32_sha256'],
                             sha256(outputs[i].tobytes()).hexdigest())
            ref = self.x[i // 2].astype('f8') @ self.w[i].astype('f8').T
            np.testing.assert_allclose(data['ref'][i], ref, rtol=1e-12)
        self.assertEqual(outputs.tobytes(), data['y'].tobytes())
        self.assertEqual(report['output_fp32_sha256'], sha256(outputs.tobytes()).hexdigest())

    def test_reject_wrong_inputs(self):
        packed = pack6(self.w[0])[0]
        with self.assertRaises(ValueError):
            evaluate(self.w[0], self.x[0, :-1], packed)
        for offset in (0, 95, 97):
            corrupted = packed.copy()
            corrupted[-1, -1, offset] ^= 1
            with self.assertRaisesRegex(ValueError, 'archive bytes'):
                evaluate(self.w[0], self.x[0], corrupted)
        for key in ('a', 't'):
            tiles = [dict(tile) for tile in self.tiles]
            tiles[1][key] = tiles[1][key].copy()
            tiles[1][key].view('u1').flat[-1] ^= 1
            with self.assertRaisesRegex(ValueError, 'broadcast'):
                summarize(tiles)
