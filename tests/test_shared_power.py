"""Checks requiring neither a model, a netlist nor a local transistor library."""
from collections import defaultdict
from pathlib import Path
import tempfile
import unittest
import numpy as np

from tools.shared_power import Buffer, activity, energy, load_buffers, sram_output, _budget, _check_probes
from tools.shared_relay import _architecture, _table, _sample


class SharedPowerTest(unittest.TestCase):
    def test_per_bit_activity_and_hold(self):
        # Bit 7 of the second byte on lane 7 is high at the first beat
        # of each of wave 0's 16 rows. Its first state is not a rising edge.
        a=np.zeros((32,32,128),'i1')
        t=np.ones((32,32),'<f4')
        a[7,0,1]=-128
        t[8,0]=2
        r=activity(a,t)
        self.assertEqual(r['read_edges']['code'],dict(rise=15,fall=16))
        self.assertEqual(r['bits']['code']['rise'][7*128+15],15)
        self.assertEqual(r['write_edges']['code'],dict(rise=0,fall=1))
        # Scale changes only on a new group, never on the seven hold beats.
        sig=int.from_bytes(np.float32(1).tobytes(),'little') ^ int.from_bytes(np.float32(2).tobytes(),'little')
        edges=sig.bit_count()
        self.assertEqual(r['read_edges']['scale'],dict(rise=16*edges,fall=16*edges))
        self.assertEqual(r['bits']['scale']['rise'][30],16)
        self.assertEqual(r['write_edges']['scale'],dict(rise=edges,fall=edges))
        self.assertEqual(r['read_words'],{'code':16384,'scale':2048})
        self.assertEqual(r['write_words'],{'code':1024,'scale':128})
        t[20,1]=np.nan
        with self.assertRaises(ValueError):
            activity(a,t)

    def test_buffer_bilinear_and_bounds(self):
        surf=(1.,11.,7.,21.)
        b=Buffer(1.,2.,1.,1.,(1.,3.),(0.,2.),dict(rise=(surf,)*3,fall=((1.,)*4,)*3))
        self.assertEqual(b.lookup(2.,1.),(10.,)*3)
        self.assertEqual(b.lookup(3.,2.),(21.,)*3)
        self.assertEqual(b.lookup(1.,0.,'fall'),(1.,)*3)
        for slew,cap in [(0,1),(4,1),(1,-1),(2,float('inf')),(float('nan'),1)]:
            with self.assertRaises(ValueError):
                b.lookup(slew,cap)
        with self.assertRaises(ValueError):
            b.lookup(1.,1.,'rise_fall')
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/'changed.lib'
            path.write_text('invalid')
            with self.assertRaises(ValueError):
                load_buffers(path)

    def test_macro_transition_conventions(self):
        delay,slew=sram_output(5.)
        self.assertEqual(delay,0.309)
        self.assertAlmostEqual(slew,0.006)
        delay,slew=sram_output(252.5,'scale')
        self.assertEqual(delay,0.302)
        self.assertAlmostEqual(slew,0.118*2/3)
        for cap in (0,501,float('nan')):
            with self.assertRaises(ValueError):
                sram_output(cap)

    def test_energy_dimensions(self):
        p={'code':dict(clk=2,ce_in=1)}
        m={'code':dict(count=1,leak_nW=3.,input_fF=dict(clk=2.,ce_in=4.),
                       internal_fJ_per_edge=dict(clk=4.,ce_in=3.))}
        e=energy(p,m,1)
        self.assertAlmostEqual(e['leakage'],12e-9,places=15)
        self.assertAlmostEqual(e['dynamic'],(11+4*1.1**2)*1e-6,places=15)
        self.assertAlmostEqual(e['total'],e['dynamic']+e['leakage'],places=15)
        p['code']['clk']=-1
        with self.assertRaises(ValueError):
            energy(p,m,1)

    def test_offline_budget_and_probe_mismatch(self):
        # Independent synthetic edge counts. No dependency on generated evidence.
        pins={}
        macros={}
        for k,n in (('code',32),('scale',1)):
            pins[k]=dict(addr_in=5000*n,we_in=2*n,ce_in=5000,wd_in=1000,
                         clk=2*17513*n,w_mask_in=0)
            macros[k]=dict(count=n,leak_nW=100.,input_fF=dict.fromkeys(pins[k],1.),
                           internal_fJ_per_edge=dict.fromkeys(pins[k],2.))
        proxy=_budget(pins,macros,{k:dict(rise=3,fall=3) for k in pins})
        for key,val in proxy['single_nJ'].items():
            self.assertAlmostEqual(val,sum(x[key] for x in proxy['single_by_stage'].values()))
            self.assertEqual(proxy['private_eight_nJ'][key],8*val)
        self.assertAlmostEqual(proxy['output_sensitivity_nJ_per_added_fF_on_each_bit'],
                               0.5*12*1.1**2*1e-6)
        lut={i:dict(rise=[1.,2.,3.],fall=[3.,4.,5.],leak_nW=1.) for i in range(6)}
        sta={i:dict(rise=[1.,2.],fall=[3.,4.],leak_nW=1.,internal_pair_fJ=8.) for i in lut}
        _check_probes(lut,sta)
        sta[0]['rise'][1]+=0.01
        with self.assertRaises(ValueError):
            _check_probes(lut,sta)

    def test_relay_table_variants(self):
        scalar='rise_power(scalar){values("0.0");}'
        row='rise_power(Hidden_power_7){ index_1("0,1"); values("-2,2"); }'
        grid='rise_power(Power_7_7){index_1("1,3");index_2("0,2");values("1,11","7,21");}'
        self.assertEqual(_table(scalar,'rise_power')(.005),0.)
        self.assertEqual(_table(row,'rise_power')(.25),-1.)
        self.assertEqual(_table(grid,'rise_power')(2.,1.),10.)
        with self.assertRaises(ValueError):
            _table(grid,'rise_power')(2.,3.)
        with self.assertRaises(ValueError):
            _architecture(dict(cells={},ports=dict(clk={'bits':[1]},bus={'bits':[2]})))

    def test_relay_partition_and_exclusions(self):
        # Constant internal-energy tables isolate the external charge partition.
        lut=defaultdict(lambda:lambda *args:1.)
        tree=(0,[(1280,[])])
        curves=((0.01,)*4, (0.05,)*4, (1.,)*4)
        b=Buffer(1.,2000.,1.,1.,(.001,.10),(.1,2000.),dict(rise=curves,fall=curves))
        leaf=dict(mux_A_fF=1.,mux_B_fF=10.,mux_S_fF=1.,dff_CK_fF=2.,dff_D_fF=3.,
                  dff_leak_nW=15.,mux_leak_nW=8.)
        bits={k:dict(rise=[1]*n,fall=[1]*n) for k,n in [('code',1024),('scale',256)]}
        def sample(cap,**kw):
            return _sample(lut,tree,b,leaf,[cap]*1280,dict(bits=bits),**kw)
        r=sample(3.)
        terms=r['command_terms_fJ']
        n=r['events']
        self.assertEqual(n,2*1280)
        self.assertAlmostEqual(terms['q_feedback_fJ'],0.5*n*leaf['mux_A_fF']*1.1**2)
        self.assertAlmostEqual(terms['d_pin_fJ'],0.5*n*leaf['dff_D_fF']*1.1**2)
        self.assertAlmostEqual(terms['ck_pin_fJ'],1280*16493*leaf['dff_CK_fF']*1.1**2)
        self.assertAlmostEqual(r['load_nJ'],1024*r['per_extra_idle_cycle_nJ'])
        self.assertAlmostEqual(r['relay_nJ']-sample(3.,qn=False)['relay_nJ'],
                               terms['qn_internal_fJ']*1e-6)
        leaf['mux_B_fF']=1.
        self.assertEqual(r,sample(8.))
        delta=sample(3.,stub=1.)['relay_nJ']-r['relay_nJ']
        self.assertAlmostEqual(delta,(1280*17517+n)*1.1**2*1e-6)


if __name__=='__main__':
    unittest.main()
