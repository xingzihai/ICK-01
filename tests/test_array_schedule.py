"""Independent trajectory and bandwidth checks for the finite projection array."""
from dataclasses import replace
import json
from pathlib import Path
import tempfile
import unittest

from tools.array_schedule import (
    A_BYTES, Array, EXEC, HZ, MODEL, POLICIES, Phase, ROOT, W_BYTES,
    evaluate, phases, simulate, trace_file,
)


class ArrayScheduleTest(unittest.TestCase):
    def test_first_command_and_overlap(self):
        hw=Array(1,1)
        log=[]
        a=simulate(Phase((('q',48),),9),hw,log.append)
        self.assertEqual(a['cycles'],4096+3*(1+2*4122))
        self.assertEqual(log[0]['w_interval'],[0,4096])
        self.assertEqual(log[0]['a_interval'],[0,512])
        self.assertEqual(log[1]['w_interval'],[4097,8193])
        self.assertIsNone(log[1]['a_interval'])
        self.assertEqual(a['activation_fill_B'],2*A_BYTES)
        self.assertEqual(a['weight_fill_B'],3*W_BYTES)
        self.assertEqual(a['weight_exposed_cycles'],4096-512)

    def test_one_weight_across_windows(self):
        p=Phase((('k',16),),33)
        a=simulate(p,Array(1,1))
        self.assertEqual(a['cycles'],4096+1+4*4122+256+1+4122)
        self.assertEqual(a['active_hits'],1)
        self.assertEqual(a['activation_source_B'],5*A_BYTES)
        self.assertEqual(a['weight_source_B'],W_BYTES)

    def test_orders_and_slot_retention(self):
        # Three tiles, three A windows. A ping-pong pair can retain two W tiles.
        p=Phase((('k',48),),65)
        w,a,g=[simulate(p,Array(1,1,policy=k)) for k in POLICIES]
        self.assertEqual([s['weight_fill_B']//W_BYTES for s in (w,a,g)],[3,9,3])
        self.assertEqual([s['activation_fill_B']//A_BYTES for s in (w,a,g)],[27,9,18])
        self.assertEqual(g['other_slot_hits'],4)
        self.assertEqual(g['active_hits'],2)

    def test_two_dimensional_multicast_and_independent_services(self):
        p=Phase((('gate',32),),64)
        hw=Array(4,2,fanout=2,ext_Bps=12*HZ,act_Bps=16*HZ)
        a=simulate(p,hw)
        self.assertEqual(a['weight_source_B'],2*50176)
        self.assertEqual(a['weight_fill_B'],4*50176)
        self.assertEqual(a['activation_source_B'],8*33792)
        self.assertEqual(a['activation_fill_B'],16*33792)
        self.assertEqual(a['cycles'],max((2*50176+11)//12,8*33792//16)+1+4*4122)
        b=simulate(p,replace(hw,fanout=1))
        self.assertEqual(b['weight_source_B'],a['weight_fill_B'])
        self.assertEqual(b['activation_source_B'],a['activation_fill_B'])
        self.assertEqual(b['cycles'],2*8*33792//16+1+4*4122)

    def test_replay_cold_and_warm_slots_masks_and_tails(self):
        # Nonmultiples in N, K, token count, number of rows and columns.
        for policy in POLICIES:
            hw=Array(7,3,waves=2,fanout=2,policy=policy)
            p=Phase((('q',31),('k',17),('v',3)),75,k=4101,part=1,first=11)
            log=[]
            metrics=simulate(p,hw,log.append)
            self.assertEqual(metrics['useful_MAC'],51*75*5)
            self.assertEqual(metrics['waves'],5*10)
            flags=set()
            weights={}
            acts={}
            end=0
            prev={}
            for record in log:
                issue=record['issue']
                self.assertGreaterEqual(issue,end)
                workers=set()
                if record['a_interval']:
                    self.assertEqual(record['a_interval'][0],end)
                    self.assertLessEqual(record['a_interval'][1],issue)
                if record['w_interval']:
                    self.assertLessEqual(record['w_interval'][1],issue)
                for cmd in record['commands']:
                    c=cmd['cluster']
                    self.assertNotIn(c,workers)
                    self.assertLess(c,7)
                    workers.add(c)
                    self.assertEqual((cmd['valid_k'],cmd['k']),(5,4096))
                    slot=c,cmd['slot']
                    w=cmd['tensor'],cmd['row'],cmd['k']
                    a=cmd['first_token'],cmd['tokens']
                    if cmd['load_weight']:
                        self.assertIsNotNone(record['w_interval'])
                        if c in prev:
                            self.assertNotEqual(prev[c],cmd['slot'])
                        weights[slot]=w
                    if cmd['load_activation']:
                        self.assertIsNotNone(record['a_interval'])
                        acts[c]=a
                    self.assertEqual(weights[slot],w)
                    self.assertEqual(acts[c],a)
                    self.assertIn(cmd['waves'],(1,2))
                    for r in range(cmd['row'],cmd['row']+cmd['rows']):
                        for t in range(a[0],a[0]+a[1]):
                            key=(cmd['tensor'],r,t)
                            self.assertNotIn(key,flags)
                            flags.add(key)
                prev={cmd['cluster']:cmd['slot'] for cmd in record['commands']}
                end=record['end']
                self.assertEqual(end,issue+1+EXEC*max(x['waves'] for x in record['commands']))
            self.assertEqual(end,metrics['cycles'])
            self.assertEqual(flags,{(name,r,t) for name,n in p.tensors
                                    for r in range(n) for t in range(11,86)})

    def test_export_phase_order_and_down_reduction(self):
        hw=Array(128,4)
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/'plan.jsonl'
            trace_file(path,hw,4,True)
            with path.open() as f:
                first=json.loads(next(f))
                self.assertEqual(first['body_repeats'],36)
                layouts=[]
                count=0
                for line in f:
                    entry=json.loads(line)
                    if 'phase' in entry:
                        layouts.append(entry['layout'])
                    else:
                        count+=len(entry['commands'])
                self.assertEqual([x['part'] for x in layouts if x['k']==12288],[0,1,2])
                self.assertEqual(count,2944+9496)
        body,head=phases(1024,False)
        self.assertEqual((head.first,head.tokens),(1023,1))
        self.assertEqual(len(body),6)

    def test_short_group_reassigns_idle_columns(self):
        log=[]
        p=Phase((('q',64),),65)
        simulate(p,Array(4,2),log.append)
        self.assertEqual(len(log),3)
        tail=log[-1]['commands']
        self.assertEqual([c['tile_id'] for c in tail],[0,1,2,3])
        self.assertTrue(all(c['window_id']==2 and c['tokens']==1 for c in tail))

    def test_qwen_decode_data_contract(self):
        a=evaluate(Array(),4,True,4096,True)
        old=json.loads((ROOT/'results/wide6.json').read_text())['estimate']
        self.assertEqual(a['external_B'],old['step_bytes'])
        self.assertEqual(a['weight_source_B']+a['external']['lookup_B'],old['matrix_and_lookup_bytes'])
        self.assertEqual(a['useful_slot_fraction'],0.5)
        self.assertEqual(a['external']['kv_read_B']+a['external']['kv_write_B'],old['kv_io_bytes'])
        self.assertEqual(a['totals']['useful_MAC'],4*(MODEL.body+MODEL.embed))
        self.assertEqual(a['local']['ordered_down_fp32_adds'],2*4*4096*36)

    def test_qwen_prefill_coverage_and_bottleneck(self):
        hw=Array()
        a=evaluate(hw,detail=True)
        self.assertEqual(a['totals']['useful_MAC'],MODEL.body*1024+MODEL.embed)
        self.assertEqual(a['totals']['waves'],2944*36*128+9496)
        self.assertEqual(a['external']['kv_read_B'],0)
        self.assertEqual(a['external']['kv_write_B'],1024*74880)
        self.assertEqual(a['weight_source_B'],(2944*36*4+9496)*50176)
        self.assertEqual(a['external_B'],a['weight_source_B']+1024*(3136+74880))
        self.assertLess(a['modeled_ms'],evaluate(replace(hw,act_Bps=hw.act_Bps//4))['modeled_ms'])
        self.assertEqual(a['window_storage_B'],256*230*1024)
        self.assertEqual(a['serial_merge_sensitivity'][0]['extra_cycles'],2*36*4096*1024)
        self.assertEqual(a['serial_merge_sensitivity'][1]['extra_cycles'],2*36*4096*1024//8)

    def test_input_validation(self):
        for args in (dict(clusters=0),dict(waves=5),dict(fanout=0),dict(ext_Bps=0),
                     dict(policy='unsupported'),dict(columns=257)):
            with self.assertRaises(ValueError):
                Array(**args)
        for n in (0,-1,1.1):
            with self.assertRaises(ValueError):
                Phase((('q',16),),n)
        with self.assertRaises(ValueError):
            Phase((('q',16),),8,part=1)


if __name__=='__main__':
    unittest.main()
