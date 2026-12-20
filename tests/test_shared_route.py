"""Physical channel allocator checks independent of the power estimator."""
import csv
from io import StringIO
import unittest
from tools.shared_route import BITS, allocate, assign, channels, inspect, topology


class SharedRouteTest(unittest.TestCase):
    def test_limits_and_collisions(self):
        self.assertEqual(len(channels(20)),1356)
        self.assertEqual(len(channels(25)),1270)
        with self.assertRaises(ValueError):
            allocate(blocked_percent=25)
        for bad in (-1,101,.2):
            with self.assertRaises(ValueError):
                channels(bad)
        lanes=allocate()
        lanes[1]=lanes[0]
        with self.assertRaises(ValueError):
            assign(2,'shared',tracks=lanes)
        lanes[1]=0
        with self.assertRaises(ValueError):
            assign(2,'shared',tracks=lanes)

    def test_guardband_height_and_area(self):
        from tools.shared_route import guardband
        g=guardband()
        self.assertEqual(g['min_row_multiple_height_um'],1484)
        for h in (1400,1482.6,1484,1520):
            free=channels(25,height_um=h)
            self.assertEqual((len(free)-1280)/len(free)>=.05,h>=1484)
        lanes=allocate(blocked_percent=25,height_um=1520)
        self.assertEqual(len(set(lanes)),1280)
        self.assertEqual(g['free_tracks'],103)
        for r in g['shared']:
            self.assertAlmostEqual(r['added_envelope_mm2'],(r['n']+1)*528*120/1e6)
        with self.assertRaises(ValueError):
            channels(height_um=1000)

    def test_invalid_trees_and_overlaps(self):
        t=topology(8,'shared')
        t['root'][0]['dst']='root'
        with self.assertRaises(ValueError):
            inspect(t,8)
        t=topology(8,'shared')
        t['root'].pop()
        with self.assertRaises(ValueError):
            inspect(t,8)
        # Tighter repeater spacing moves a station into a hard W macro.
        with self.assertRaises(ValueError):
            assign(8,'shared',spacing_um=200)
        self.assertEqual(assign(8,'shared',spacing_um=528)['buffers'],7*BITS)

    def test_replay_all_intervals(self):
        for n in (1,2,4,8):
            for mode in ('shared','private'):
                f=StringIO()
                r=assign(n,mode,write=f)
                owners={}
                reach={}
                paths={}
                wire=0
                pins=0
                for group,lane,driver,sink,layer,row,x,y in csv.reader(f.getvalue().splitlines()):
                    index=int(lane)
                    group=int(group)
                    x,y=float(x),float(y)
                    self.assertTrue(0<=min(x,y)<max(x,y)<=r['floorplan_width_um'])
                    self.assertTrue(index in range(BITS))
                    self.assertIn(layer,['M5','M7'])
                    coord=.07+int(row)*(.8 if layer=='M7' else .28)
                    self.assertTrue(9.8<=coord<=1390.2)
                    if layer=='M7':
                        self.assertNotEqual(int(row)%5,0)
                        self.assertFalse(any(a-.4<=coord<=a+8.4 for a in (256,700,1096)))
                    owners.setdefault((layer,row),[]).append(sorted((x,y)))
                    src=group,index,driver
                    dst=group,index,sink
                    self.assertNotIn(dst,reach)
                    reach[dst]=src
                    wire+=abs(x-y)*(.117491 if layer=='M7' else .109256)
                    paths[dst]=abs(x-y)
                    pins+=sink.startswith('q')
                self.assertEqual(pins,n*BITS)
                self.assertEqual(len(paths),r['segments'])
                self.assertAlmostEqual(wire/1000,r['wire_cap_pf'],places=5)
                longest=0
                for node in paths:
                    if node[-1].startswith('q'):
                        length=0
                        while node[-1]!='root':
                            length+=paths[node]
                            node=reach[node]
                        longest=max(longest,length)
                self.assertAlmostEqual(longest,r['max_path_um'])
                for spans in owners.values():
                    spans.sort()
                    self.assertTrue(all(x[1]<=y[0] for x,y in zip(spans,spans[1:])))


class RouteTimingTest(unittest.TestCase):
    def test_spef_geometry_and_sink_pin(self):
        from tools.shared_route_sta import netlist,spef
        for n in (1,2,4,8):
            for spacing in (320,528):
                tree=topology(n,'shared',spacing_um=spacing)
                v=netlist(tree,'scale','BUF_X4')
                self.assertEqual(v.count('BUF_X4 '),len(tree)-1)
                self.assertEqual(v.count('MUX2_X1 '),n)
                self.assertIn('[255:1]',v)
                for scale in (1,2):
                    blocks=spef(tree,scale).split('*D_NET ')[1:]
                    self.assertEqual(len(blocks),len(tree))
                    for b in blocks:
                        name,cap=b.splitlines()[0].split()
                        c=b.split('*CAP\n')[1].split('*RES')[0].splitlines()
                        r=b.split('*RES\n')[1].split('*END')[0].splitlines()
                        self.assertAlmostEqual(sum(float(s.split()[2]) for s in c),float(cap))
                        self.assertAlmostEqual(sum(e['c_ff']*scale for e in tree[name]),float(cap))
                        self.assertEqual(len(r),len(tree[name]))
                        for line,edge in zip(r,tree[name]):
                            pin=':A' if edge['dst'].startswith('b') else ':B'
                            self.assertEqual(line.split()[2],edge['dst']+pin)
                            self.assertAlmostEqual(float(line.split()[3]),edge['r_ohm']*scale)
