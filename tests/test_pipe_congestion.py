"""Compact cross checks for guide demand and per-edge attribution."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
import json

import numpy as np
from tools import pipe_congestion as c


class CongestionTest(TestCase):
    def test_wire_classes(self):
        self.assertEqual(c.endpoint('c[0]/source[13]','ick_pipe_lane','fabric'),'A')
        self.assertEqual(c.endpoint('source[21]','','lane'),'A')
        self.assertEqual(c.endpoint('c[0]/data[13]','ick_pipe_lane','fabric'),'O')
        self.assertEqual(c.endpoint('out_data[13]','','fabric'),'O')
        self.assertEqual(c.endpoint('w_data[13]','','fabric'),'Win')
        self.assertEqual(c.endpoint('hi/weight_scale[12]','ick_projection','lane'),'W')
        self.assertEqual(c.endpoint('a_data[1001]','','local'),'Ain')

    def test_guide_and_pressure(self):
        # Two nets share one congested edge. The A guide also covers
        # one empty edge and a one-cell terminal shape on the same line.
        with TemporaryDirectory() as name:
            root=Path(name)
            guide=root/'example.guide'
            guide.write_text('a\n(\n0 0 18900 6300 Metal3\n0 0 6300 6300 Metal3\n)\n'
                             'w\n(\n0 0 12600 6300 Metal3\n)\n')
            arcs,count=c.guides(guide,{'a':0,'w':2},(3,1))
            self.assertEqual(count,2)
            (root/'Metal3.bin').write_bytes(bytes([3,2,1,2,2,1]))
            heat=np.zeros((1,1),int)
            prof=np.zeros((3,8),int)
            result=c.analyze_layer(root/'Metal3.bin',arcs['Metal3'],(3,1),0,np.zeros((1,1,8)),
                                   heat,prof,np.zeros(3,int),np.zeros((3,1),np.uint8))
            self.assertEqual(result['pressure']['W'],.5)
            self.assertEqual(result['pressure']['A'],.5)
            self.assertEqual(result['unassigned'],1)
            self.assertEqual(heat[0,0],2)
            np.testing.assert_array_equal(prof[:,0],[1,1,0])
            np.testing.assert_array_equal(prof[:,2],[1,0,0])

    def test_archive(self):
        report=json.loads(c.TARGET.read_text())
        self.assertTrue(c.verify_congestion(report))
        self.assertEqual(c.HTML.read_text(),c.render(report))
        report['designs']['refined']['V']['heat'][0][0]+=1
        with self.assertRaises(ValueError):
            c.verify_congestion(report)
