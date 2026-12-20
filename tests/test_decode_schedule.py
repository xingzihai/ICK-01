"""Independent cycle, line, and lease checks for the fixed four-request workload."""
from dataclasses import replace
import unittest

from tools.decode_schedule import (
    BASE, Fabric, HZ, PREFIX, activation, report, simulate, stripes, weight,
)


class DecodeScheduleTest(unittest.TestCase):
    def replay(self, streams, groups, record, line, ports, rate, max_lines, head, other):
        # Round-robin valid beats in (beat, stream) order. A receiver has one
        # input port and cannot see two handshakes on the same clock edge.
        states = [0]*streams
        beats = [(s, b) for b in range(8) for s in range(streams)]
        width = min(streams, ports)
        peak = send = 0
        for i in range(0, len(beats), width):
            active = beats[i:i+width]
            self.assertEqual(len(set(s for s, _ in active)), len(active))
            for s, b in active:
                self.assertEqual(states[s], b)
                states[s] += 1
            peak = max(peak, sum(head if b==0 else other for _, b in active))
            send += 1
        self.assertEqual(states, [8]*streams)

        # Feed integer line credits one tick at a time. Never allocate a
        # page until its last word has left the send ports.
        lines = (streams*record+line-1)//line
        paced = rate*send >= lines*line*HZ
        group = cycle = credit = received = 0
        page_free = [0]*3
        first = None
        observed = []
        while group < groups:
            if paced and cycle < group*send:
                cycle += 1
                continue
            credit += rate
            grants, credit = divmod(credit, line*HZ)
            self.assertLessEqual(grants, max_lines)
            for _ in range(grants):
                if first is None:
                    first = cycle
                    self.assertGreaterEqual(cycle, page_free[group%3])
                received += 1
                if received == lines:
                    if observed:
                        self.assertGreaterEqual(cycle+1, observed[-1][-1])
                    page_free[group%3] = cycle+1+send
                    observed.append((first, cycle+1, cycle+1+send))
                    first, received, group = None, 0, group+1
                    if paced or group == groups:
                        credit = 0
                        break
            cycle += 1
        self.assertEqual(observed, list(stripes(streams, groups, record, line, ports, rate)))
        return observed[-1][-1], peak

    def test_line_and_send_port_replay(self):
        for n, p, rate in [(64,64,BASE.ext_Bps), (64,48,BASE.ext_Bps),
                           (64,32,BASE.ext_Bps), (24,64,BASE.ext_Bps), (64,64,BASE.ext_Bps*9//10)]:
            ticks, peak = self.replay(n, 512, 98, 64, p, rate, 12, 14, 12)
            self.assertEqual(ticks, weight(n, Fabric(w_ports=p, ext_Bps=rate)).ready)
            self.assertEqual(peak, min(n,p)*14)
        for p, rate in [(4,BASE.act_Bps), (2,BASE.act_Bps), (4,BASE.act_Bps//2)]:
            ticks, peak = self.replay(8, 32, 1056, 16, p, rate, 33, 160, 128)
            self.assertEqual(ticks, activation(Fabric(a_ports=p, act_Bps=rate)).ready)
            self.assertEqual(peak, p*160)

    def test_round_barriers_and_shared_resources(self):
        for cross in (False, True):
            trace = []
            result = simulate(Fabric(cross_phase=cross), trace.append)
            ext = [(0, (PREFIX*HZ+BASE.ext_Bps-1)//BASE.ext_Bps)]
            local = []
            tags = set()
            prev = None
            for row in trace:
                l, p, first = row['layer'], row['phase'], row['first_tile']
                boundary = first == 0
                n = row['clusters']
                w0, w1 = row['weight']
                ext.append((w0, w1))
                self.assertLessEqual(w1, row['issue'])
                self.assertEqual(row['retire']-row['issue'], 4123)
                self.assertEqual(row['end']-row['retire'], 16*((n+15)//16))
                local.append((row['retire'], row['end']))
                if prev is not None:
                    self.assertNotEqual(prev['slot'], row['slot'])
                    self.assertGreaterEqual(row['issue'], prev['end'])
                    if cross or not boundary:
                        self.assertEqual(w0, prev['issue']+1)
                    else:
                        self.assertEqual(w0, row['activation'][0])
                self.assertEqual(bool(row['activation']), boundary)
                self.assertEqual(bool(row['kv']), boundary and p==1)
                self.assertEqual(bool(row['merge']), boundary and (p==5 or (l>0 and p in (0,6))))
                if boundary:
                    a0, a1 = row['activation']
                    self.assertGreaterEqual(a0, prev['end'] if prev else ext[0][1])
                    self.assertEqual(a1-a0, 528)
                    self.assertGreaterEqual(row['issue'], a1)
                    local.append((a0, a1))
                    for key, resource in [('kv', ext), ('merge', local)]:
                        if row[key]:
                            start, end = row[key]
                            self.assertGreaterEqual(start, prev['end'])
                            self.assertEqual(end, a0)
                            resource.append((start, end))
                for tile in range(first, first+n):
                    tag = l, p, tile
                    self.assertNotIn(tag, tags)
                    tags.add(tag)
                prev = row
            self.assertEqual(len(tags), 115480)
            for intervals in (ext, local):
                intervals.sort()
                for (_, b), (c, _) in zip(intervals, intervals[1:]):
                    self.assertLessEqual(b, c)
            self.assertEqual(trace[-1]['clusters'], 24)
            self.assertEqual(trace[-1]['end'], result['cycles'])
            self.assertEqual(sum(result['cycle_breakdown'].values()), result['cycles'])

    def test_work_and_capacity(self):
        r = report()
        cold, cross = r['cold'], r['cross_phase']
        counts = cross['counts']
        self.assertEqual(counts['rounds'], 36*(6+4+24+4*3)+149)
        self.assertEqual(counts['phases'], 217)
        self.assertEqual(counts['prefetch_boundaries'], 216)
        self.assertEqual(counts['kv_services'], 36)
        self.assertEqual(counts['merge_sweeps'], 72)
        self.assertEqual(counts['merge_B'], 72*4096*4*12)
        self.assertEqual(cross['cycle_breakdown']['merge'], 72*(2048+4))
        self.assertEqual(counts['output_B'], 115480*16*8*4)
        self.assertEqual(counts['weight_link_B'], 115480*50176 + 16*512)
        self.assertEqual(counts['external_B'], 7021470464 + 8192)
        self.assertEqual(counts['activation_source_B'], 217*8*33792)
        self.assertEqual(r['buffers']['weight_pages_B'], 3*64*98)
        self.assertEqual(r['buffers']['activation_pages_B'], 3*8*1056)
        self.assertEqual(r['buffers']['output_collectors_B'], 64*16*32)
        self.assertEqual(cross['cycle_breakdown']['execute'], 1805*4123)
        self.assertGreater(cold['cycles'], cross['cycles'])
        self.assertEqual(cold['cycles']-cross['cycles'],
                         cold['cycle_breakdown']['exposed_weight']-cross['cycle_breakdown']['exposed_weight'])

    def test_backpressure_and_rate_changes(self):
        base = simulate()
        for ports in (1, 4, 16):
            direct = simulate(Fabric(buffered=False, out_ports=ports))
            staged = simulate(Fabric(out_ports=ports))
            c, d = direct['cycle_breakdown'], staged['cycle_breakdown']
            self.assertEqual(c['output_drain'], 0)
            self.assertEqual(d['output_stalls'], 0)
            self.assertEqual(c['output_stalls']+1805*16, d['output_drain'])
            self.assertEqual(direct['output_staging_B'], 0)
            self.assertEqual(direct['counts'], staged['counts'])
        for kw in (dict(w_ports=48), dict(a_ports=2), dict(out_ports=4),
                   dict(ext_Bps=BASE.ext_Bps*9//10), dict(act_Bps=BASE.act_Bps//2)):
            slow = simulate(replace(Fabric(), **kw))
            self.assertGreater(slow['cycles'], base['cycles'])
            self.assertEqual(slow['counts'], base['counts'])
        for kw in (dict(w_ports=0), dict(out_ports=65), dict(a_ports=9),
                   dict(ext_Bps=12*64*HZ+1), dict(act_Bps=1)):
            with self.assertRaises(ValueError):
                Fabric(**kw)
