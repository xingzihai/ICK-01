"""Geometry, profile and offline checks. No DEF or sparse solver needed."""
from importlib.util import find_spec
import json
import numpy as np
import unittest
from tools import silicon_grid as grid, silicon_grid_ir as ir


class SiliconGridTest(unittest.TestCase):
    def test_flip_and_landing(self):
        self.assertEqual(grid.transform(10,20,100,'FS',(4,2,6,4,10)),(4,(12,110,14,114)))
        g = grid.Grid()
        g.add('VDD',4,(12,110,14,114))
        self.assertEqual(g.contact('VDD',4,13,112,(1,2)),0)
        with self.assertRaises(ValueError):
            g.contact('VSS',4,13,112,(1,2))
        with self.assertRaises(ValueError):
            g.contact('VDD',4,30,112,(1,2))
        with self.assertRaises(ValueError):
            g.add('VSS',4,(10,110,14,120))

    def test_via_dimensions(self):
        name,spec = grid.via_spec('- via4_5_test + VIARULE rule + CUTSIZE 190 190 '
            '+ LAYERS Metal4 Via4 Metal5 + CUTSPACING 220 220 '
            '+ ENCLOSURE 215 50 50 15 + ROWCOL 1 3 ;')
        self.assertEqual(spec,(4,3,(720,145),(555,110)))

    def test_geometry_offline(self):
        report = json.loads(ir.GRID.read_text())
        self.assertTrue(grid.verify_grid(report))
        self.assertEqual(len(report['omitted_crossings']),20)
        for gap in report['omitted_crossings']:
            x1,y1,x2,y2 = gap['xy_nm']
            self.assertEqual((x2-x1,y2-y1,gap['net']),(1440,140,'VDD'))
        self.assertEqual(sum(r['macro_rectangles'] for r in report['rails'].values()),16048)
        report['omitted_crossings'][0]['macro'] = True
        with self.assertRaises(ValueError):
            grid.verify_grid(report)


    def test_local_geometry(self):
        report = json.loads(ir.LOCAL_GRID.read_text())
        self.assertTrue(grid.verify_grid(report))
        self.assertEqual(report['omitted_crossings'],[])
        self.assertEqual(report['m4_m5_crossings'],191836)
        min_vss = min(row['min_contacts'] for row in report['terminals'] if row['pin']=='VSS!')
        self.assertEqual(min_vss,3)
        report['pin_to_net']['VDDARRAY!'] = 'VSS'
        with self.assertRaises(ValueError):
            grid.verify_grid(report)

    @unittest.skipUnless(find_spec('scipy'),'optional sparse solver')
    def test_dirichlet_chain(self):
        a,b,r,src = map(np.asarray,([0,1],[1,2],[5.,10.],[0]))
        loads = np.array([[0.,0.],[.01,.02],[.02,.04]])
        v,amps,feed,kcl,loss = ir.solve(3,a,b,r,src,loads)
        np.testing.assert_allclose(v[:,0],[0.,.15,.35])
        np.testing.assert_allclose(v[:,1],v[:,0]*2)
        np.testing.assert_allclose(feed,[[.03,.06]])
        np.testing.assert_allclose(amps[:,0],[.03,.02])
        np.testing.assert_allclose(loss,[.0085,.034])
        self.assertTrue(np.all(kcl<1e-12))
        with self.assertRaises(ValueError):
            ir.solve(4,a,b,r,src,np.vstack([loads,[[.1,.1]]]))

    def test_local_ir(self):
        report = json.loads((ir.OUT/'silicon_local_grid_ir.json').read_text())
        self.assertTrue(ir.verify_grid_ir(report,local=True))
        self.assertEqual(report['tech']['ohm_per_cut'],{
            'Via1':20., 'Via2':20., 'Via3':20., 'Via4':20., 'TopVia1':4., 'TopVia2':2.2})
        for p in report['rails']['VSS']['plans'].values():
            base = p['profiles']['pe60']['worst_mV']
            alt = p['profiles']['pe60_periphery']['worst_mV']
            self.assertAlmostEqual(base,alt)
        with self.assertRaises(ValueError):
            ir.verify_grid_ir(report)
        report['combined']['4x4']['max_A_at_budget'] *= 2
        with self.assertRaises(ValueError):
            ir.verify_grid_ir(report,local=True)

    def test_source_alias(self):
        with self.assertRaises(ValueError):
            ir.sources({1234:{456:0}},2,1)

    def test_energy_offline(self):
        report = json.loads((ir.OUT/'silicon_grid_ir.json').read_text())
        self.assertTrue(ir.verify_grid_ir(report))
        self.assertAlmostEqual(report['work']['sram_A'],(16.5*49.634+8*781595.392/4096)/12000)
        pair = report['combined']['8x6']['sweep']
        self.assertAlmostEqual(pair[0]['upper_mV']['pe60']*4,pair[2]['upper_mV']['pe60'])
        self.assertAlmostEqual(pair[0]['loss_mW']['pe60']*16,pair[2]['loss_mW']['pe60'])
        report['rails']['VDD']['plans']['4x4']['profiles']['sram_tt']['sum_source_A'] += .01
        with self.assertRaises(ValueError):
            ir.verify_grid_ir(report)


if __name__=='__main__':
    unittest.main()
