"""Eight-cluster sharing tests with no model files or EDA dependencies."""
import json
from pathlib import Path
import tempfile
import unittest

import numpy as np

from ick.w6 import pack6
from tools.array_bench import digest, reference as prior_reference
from tools.array_layout import stripe
from tools.shared_fixtures import (TENSOR, build_fixture, decode_tiles,
                                   first_frame, load, reference)


class SharedFixturesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        rng = np.random.default_rng(604)
        w = rng.normal(size=(128, 4096)).astype('<f4')
        cls.records, q, s = pack6(w)
        cls.q = q.reshape(8, 16, 32, 128)
        cls.s = s.reshape(8, 16, 32)
        cls.a = rng.integers(-128, 128, (32, 32, 128), dtype='i1')
        cls.t = rng.uniform(1e-5, 1.0, (32, 32)).astype('<f4')
        cls.wire = stripe(np.tile(cls.records.reshape(8, 16, 32, 98), (8, 1, 1, 1)))
        a = np.repeat(cls.a[None], 4, axis=0)
        t = np.repeat(cls.t[None], 4, axis=0)
        cls.base = (cls.q[:4], cls.s[:4], a, t, prior_reference(cls.q[:4], cls.s[:4], a, t))

    def test_one_input_eight_weight_tiles(self):
        q, s, dense = decode_tiles(self.wire, self.records)
        self.assertEqual(q.tobytes(), self.q.tobytes())
        self.assertEqual(s.tobytes(), self.s.tobytes())
        self.assertEqual(dense.nbytes, 401408)
        data = build_fixture(q, s, self.base)
        self.assertEqual(data['a'].nbytes+data['t'].nbytes, 135168)
        self.assertTrue(all(x.flags.c_contiguous for x in data.values()))
        self.assertEqual(data['y'].shape, (8, 32, 16))
        for i in (0, 4):
            other = prior_reference(q[i:i+4], s[i:i+4], self.base[2], self.base[3])
            self.assertEqual(data['y'][i:i+4].tobytes(), other.tobytes())

    def test_order_matters_and_signed_zero_is_retained(self):
        q = np.zeros_like(self.q)
        a = np.ones_like(self.a)
        s = np.ones_like(self.s)
        t = np.ones_like(self.t)
        q[0, 0, :3, 0] = [1, 1, -1]
        t[0, :3] = [2**24, 1, 2**24]
        # Ordered FP32 gives zero. FP64 or adding the first and third terms first gives one.
        q[7, 15] = -32
        a[-1] = 127
        s[7, 15] = 2.**-24
        t[-1] = 2.**-149
        y = reference(q, s, a, t)
        self.assertEqual(y[0, 0, 0], 0.)
        self.assertEqual(y[7, -1, 15].tobytes(), np.float32(-0.).tobytes())

    def test_reject_bad_weights_scales_or_anchors(self):
        for byte in (0, 95, 96, 97):
            wire = self.wire.copy()
            wire[-1, 7*98+byte] ^= 1
            with self.assertRaises(ValueError):
                decode_tiles(wire, self.records)
        with self.assertRaises(ValueError):
            decode_tiles(self.wire[:-1], self.records)
        swapped = self.wire.reshape(512, 64, 98).copy()
        swapped[:, [6, 7]] = swapped[:, [7, 6]]
        with self.assertRaises(ValueError):
            decode_tiles(swapped.reshape(512, -1), self.records)
        for i, key in enumerate(('q', 's', 'a', 't', 'y')):
            base = list(self.base)
            base[i] = base[i].copy()
            base[i].view('u1')[1].flat[-1] ^= 1
            with self.assertRaisesRegex(ValueError, 'anchor mismatch for '+key):
                build_fixture(self.q, self.s, base)
        for i, value in ((0, 32), (1, np.nan), (3, 0.), (3, np.inf)):
            inputs = [self.q, self.s, self.a, self.t]
            inputs[i] = inputs[i].copy()
            inputs[i].flat[-1] = value
            with self.assertRaises(ValueError):
                reference(*inputs)

    def test_detect_damaged_frame_and_stale_index(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d)
            raw = self.wire.tobytes()
            stream = path/(digest(raw)+'.bin')
            stream.write_bytes(raw)
            frame = dict(offset=0, stride=6272, clusters=64, layer=0, phase=0, first_tile=0,
                         slot=0, tensor=TENSOR, row=0, k=0, sha256=digest(raw))
            layout = dict(stream_sha256=digest(raw), manifest_sha256='mock', bytes=len(raw))
            index = json.dumps(dict(**layout, commands=[frame])).encode()
            layout['index_sha256'] = digest(index)
            (path/'index.json').write_bytes(index)
            self.assertEqual(first_frame(path, layout)[0].tobytes(), raw)
            stream.write_bytes(raw[:-1])
            with self.assertRaisesRegex(ValueError, 'length'):
                first_frame(path, layout)
            # Check all 64 lanes in the frame even though only 8 become fixtures.
            stream.write_bytes(raw[:-1]+bytes([raw[-1]^1]))
            with self.assertRaisesRegex(ValueError, 'corrupt'):
                first_frame(path, layout)
            (path/'index.json').write_bytes(index+b' ')
            with self.assertRaisesRegex(ValueError, 'index'):
                first_frame(path, layout)

    def test_detect_stale_output_in_serialized_file(self):
        data = build_fixture(self.q, self.s, self.base)
        with tempfile.TemporaryDirectory() as d:
            fixture, metadata = Path(d)/'real.npz', Path(d)/'report.json'
            def write():
                np.savez(fixture, **data)
                metadata.write_text(json.dumps(dict(npz_sha256=digest(fixture.read_bytes()),
                                          output_fp32_sha256=digest(data['y'].tobytes()))))
            write()
            self.assertEqual(load(fixture, metadata)[-1].tobytes(), data['y'].tobytes())
            data['y'].view('u1').flat[-1] ^= 1
            write()
            with self.assertRaisesRegex(ValueError, 'FP32'):
                load(fixture, metadata)
            fixture.write_bytes(fixture.read_bytes()[:-1])
            with self.assertRaisesRegex(ValueError, 'digest'):
                load(fixture, metadata)


if __name__ == '__main__':
    unittest.main()
