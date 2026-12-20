import unittest
from dataclasses import replace

from explore import Case, Costs, MODELS, compare, estimate


class Roofline(unittest.TestCase):
    def test_exact_image_and_io(self):
        r = estimate()
        self.assertEqual(r['params'], 8190735360)
        self.assertEqual(r['image_bytes'],4223805440)
        self.assertEqual(r['kv_bytes_per_token'],74880)
        self.assertEqual(r['step_bytes'],5129442048)
        self.assertAlmostEqual(r['min_gbs'],5.129442048/.039)
        self.assertAlmostEqual(r['per_user_tps'],27.18755,4)
        self.assertAlmostEqual(r['active_j_per_token']*r['total_tps'],r['active_w'])

    def test_different_model_shapes(self):
        self.assertEqual(MODELS['llama8'].params,8030261248)
        self.assertEqual(MODELS['qwen06'].params,596049920)
        r = estimate(Case(model='qwen06'))
        self.assertEqual(r['matrix_and_lookup_bytes']-4*528,r['image_bytes']-MODELS['qwen06'].norm_bytes)

    def test_prefix_and_capacity(self):
        r, s = estimate(),estimate(Case(shared=3072))
        self.assertEqual(r['kv_io_bytes']-s['kv_io_bytes'],3072*3*74880)
        self.assertEqual(estimate(Case(batch=1,shared=4096))['step_bytes'],
                         estimate(Case(batch=1))['step_bytes'])
        self.assertTrue(estimate(Case(images=2))['fits'])
        r = estimate(Case(images=2,context=16384))
        self.assertFalse(r['fits'])
        self.assertFalse(r['meets_mean_target'])
        self.assertIn('status',compare(r))

    def test_target_and_precision(self):
        self.assertFalse(estimate(Case(efficiency=.64))['meets_mean_target'])
        self.assertTrue(estimate(Case(efficiency=.65))['meets_mean_target'])
        self.assertIsNone(estimate(Case(step_ms=0,target=1000))['min_gbs'])
        self.assertEqual(estimate(Case(kvbits=16))['kv_bytes_per_token'],147456)
        self.assertGreater(estimate(Case(kvbits=4))['per_user_tps'],30)
        self.assertGreater(estimate(Case(wbits=8))['min_efficiency'],1)

    def test_bad_configuration(self):
        for kwargs in [dict(batch=5),dict(shared=1),dict(shared=8192),dict(efficiency=0),
                       dict(model='foo'),dict(pj_bit=float('inf')),dict(step_ms=40)]:
            with self.assertRaises(ValueError):
                estimate(Case(**kwargs))
        with self.assertRaises(ValueError):
            compare(estimate(),Costs(duty=0))

    def test_thresholds(self):
        r = estimate()
        a = Costs()
        x = compare(r,a)
        for key, goal in [('tco_parity_units',0),('tco_saving_units',a.saving)]:
            limit = x[key]
            self.assertGreaterEqual(compare(r,replace(a,units=limit))['cost_saving'],goal)
            self.assertLess(compare(r,replace(a,units=limit-1))['cost_saving'],goal)
        self.assertIsNone(compare(r,Costs(gpu_price=500))['tco_saving_units'])
        self.assertFalse(compare(r,a)['meets_scenario'])
        self.assertTrue(compare(r,Costs(units=200000))['meets_scenario'])
        self.assertFalse(compare(estimate(Case(pj_bit=12)),Costs(units=200000))['meets_scenario'])

    def test_fixed_demand(self):
        x = compare(estimate(),Costs(demand=60))
        self.assertAlmostEqual(x['gpu_duty'],.3)
        self.assertAlmostEqual(x['asic_duty']*estimate()['total_tps'],60)
        self.assertIn('status',compare(estimate(),Costs(demand=120)))


if __name__ == '__main__':
    unittest.main()
