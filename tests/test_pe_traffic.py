import itertools
import unittest

from explore import Case, estimate
from tools.pe_traffic import POLICIES, TILE, accesses, activation_traffic, model_layout, report


class TrafficTests(unittest.TestCase):
    def test_scan_matches_decoder_and_w6_archive(self):
        layout = model_layout()
        self.assertEqual(TILE, 49*1024)
        self.assertEqual(sum(layout['tiles_by_projection_per_layer'].values()), 2944)
        self.assertEqual(layout['tiles_per_scan'], 115480)
        base = estimate(Case(wbits=6, batch=4))
        self.assertEqual(layout['package_payload_B'], base['image_bytes'])
        self.assertEqual(layout['scan_B']+4*layout['lookup_per_request_B'],
                         base['matrix_and_lookup_bytes'])

    def test_formulas_against_one_slot_trace(self):
        # Check actual tile address order independently, including single-tile wrap.
        for n, b, steps, policy in itertools.product((1,2,7),(1,4,16),(1,5),POLICIES):
            with self.subTest(n=n,b=b,steps=steps,policy=policy):
                cached = None
                hits = writes = reads = 0
                for _ in range(steps):
                    order = (i for i in range(n) for _ in range(b)) if policy=='tile_first' else list(range(n))*b
                    for addr in order:
                        if cached==addr:
                            hits += 1
                        else:
                            reads += 1
                            if policy!='stream' and (policy!='pin_one_bypass_rest' or addr==0):
                                writes += 1
                                cached = addr
                r = accesses(n,b,steps,policy)
                self.assertEqual(r['hits'],hits)
                self.assertEqual(r['local_replay_read_B'],hits*TILE)
                self.assertEqual(r['local_fill_write_B'],writes*TILE)
                self.assertEqual(r['backing_matrix_read_B'],reads*TILE)

    def test_distinct_boundaries(self):
        result = report()
        self.assertEqual(result['tile']['distinct_A8_B'],16384)
        self.assertEqual(result['tile']['distinct_A8_scales_fp32_B'],512)
        for rows in (1,2,4,8,16):
            counts = activation_traffic(rows)
            self.assertEqual(counts['source_A8_B']*rows,262144)
            self.assertEqual(counts['all_row_sinks_A8_B'],262144)
        for scan in result['scans']:
            batches = scan['microbatches_per_step']
            stream,replace,pinned,first = scan['policies']
            self.assertEqual(replace['hits'],0)
            self.assertEqual(stream['local_fill_write_B'],0)
            self.assertEqual(replace['local_fill_write_B'],stream['backing_matrix_read_B'])
            self.assertEqual(pinned['hits'],batches*result['steps']-1)
            self.assertEqual(first['hit_fraction'],1-1/batches)
            self.assertEqual(first['backing_matrix_read_B']*batches,stream['backing_matrix_read_B'])

    def test_reject_invalid_cases(self):
        with self.assertRaises(ValueError):
            activation_traffic(3)
        for args in [(1,1,0,'stream'),(1,0,1,'scan_replace'),(1,1,1,'unknown')]:
            with self.assertRaises(ValueError):
                accesses(*args)
