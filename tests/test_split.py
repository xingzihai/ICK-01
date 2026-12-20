import unittest
from split_memory import evaluate, predict, page, m, w_bytes, kv_bytes


class Split(unittest.TestCase):
    def test_no_overlap(self):
        latency, hidden = predict(200,96,0)
        self.assertEqual(hidden,0)
        self.assertAlmostEqual(latency, .001+w_bytes/200e9+kv_bytes/71.6772e9)

    def test_prefetch(self):
        latency, hidden = predict(200,96,8)
        self.assertEqual(hidden%page,0)
        self.assertLessEqual(hidden,m.layers*(8<<20))
        self.assertAlmostEqual(predict(200,96,0)[0]-latency,hidden/71.6772e9)
        self.assertAlmostEqual(1/latency,29.81647,4)
        self.assertEqual(evaluate()['min_staged_weight_gbs'],151)

    def test_saturation(self):
        self.assertIsNone(evaluate(bus=32)['min_staged_weight_gbs'])
        self.assertFalse(evaluate(bus=64)['meets_target'])
        self.assertTrue(evaluate(bus=96)['meets_target'])
        self.assertAlmostEqual(predict(200,128,64)[0],predict(200,128,48)[0])


if __name__=='__main__':
    unittest.main()
