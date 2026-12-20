"""Exercise the actual parent with simplified, explicitly bounded child models."""
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from unittest import TestCase

from community.smoke import icarus
from tools.spine_flow import ROOT, RTL


def stub(name,body):
    s=(ROOT/'rtl'/(name+'.sv')).read_text()
    header=s[s.index('module '+name):]
    return header.split(');',1)[0]+');\n'+body+'\nendmodule\n'


class SpineControl(TestCase):
    def test_every_membership_and_mapped_isolation(self):
        lane=stub('ick_pipe_lane',"""
            reg lease;
            always @(posedge clk)
                if (!rst_n || release_lock) lease<=0;
                else if (acquire) lease<=1;
            assign locked=lease;
            assign w_ready=rst_n;
            initial begin checked=0; drained=0; error=0; end
        """)
        store=stub('ick_silicon_selective_store',"""
            assign filling=0;
            assign a_fault=0;
            assign hit=1;
            assign rd_data=a_data;
            assign rd_scale=a_scale;
        """)
        cc,sim=icarus()
        with TemporaryDirectory() as tmp:
            Path(tmp,'models.sv').write_text('`timescale 1ns/1ps\n'+lane+store)
            for flag in ([],['-DICK_SPINE_MAP']):
                subprocess.run([*cc,'-g2012',*flag,'-s','spine_control_tb','-o','control',
                                'models.sv',RTL,ROOT/'tests/spine_control_tb.sv'],
                               cwd=tmp,timeout=60,check=True)
                result=subprocess.check_output([*sim,'-N','control'],cwd=tmp,timeout=150,text=True)
                self.assertIn('SPINE_OK 256 masks',result)


class SpineAccounting(TestCase):
    def test_inactive_branches_and_common_cost(self):
        from tools.spine_energy import replay, NJ, WIDTH
        bundle=dict(load_fF={k:[v]*WIDTH for k,v in [('west',3),('east',7),('common',2)]},
                    enable_fF=dict(west=100,east=110),segments=5000,sinks=10240)
        mask_list=[1,16,4,128,0x33,0xcc,0xff,0x81]
        jobs=[dict(job=i,wave=0,tokens=1,mask=m,source_toggles=WIDTH)
              for i,m in enumerate(mask_list)]
        flips={'0.1':[1]*WIDTH}
        rows=replay(bundle,flips,jobs,True)
        for row,factor in zip(rows,[5,5,9,9,5,9,12,12],strict=True):
            self.assertAlmostEqual(row['nJ'],factor*NJ*WIDTH,places=5)
        flips['0.1'][0]=0
        with self.assertRaises(ValueError):
            replay(bundle,flips,jobs,True)

    def test_reject_bad_evidence(self):
        import json
        from tools.spine_report import REPORT,verify
        record=json.loads(REPORT.read_text())
        verify(record)
        record['summary']['release_to_fab']=True
        with self.assertRaises(ValueError):
            verify(record)
        record['summary']['release_to_fab']=False
        record['runs']['compact']['pvt']['slow']['unconstrained']['dynamic']=1
        with self.assertRaises(ValueError):
            verify(record)

    def test_reject_stale_admission_cycles(self):
        import json
        from tools.spine_report import REPORT
        from tools.spine_bench import validate
        r=json.loads(REPORT.read_text())['rtl']
        r['array']['jobs'][0]['cycles']-=1
        with self.assertRaises(ValueError):
            validate(r)


class ResidentChoice(TestCase):
    def test_all_pairs_of_nonempty_replica_masks(self):
        from ick.spine import assign_resident
        for a in range(1,256):
            for b in range(1,256):
                r=assign_resident([a,b],3,2)
                # Two tasks fit on a side iff both have a choice and the
                # union there contains two or more lanes.
                def fits(side):
                    return a&side and b&side and ((a|b)&side).bit_count()>=2
                if not fits(255):
                    self.assertIsNone(r)
                    continue
                x,y=r['lanes']
                self.assertTrue(a>>x&1 and b>>y&1 and x!=y)
                m=r['mask']
                self.assertEqual(m,1<<x|1<<y)
                actual=3*bool(m&0x33)+2*bool(m&0xcc)
                self.assertEqual(actual,2 if fits(0xcc) else 3 if fits(0x33) else 5)

    def test_saturated_and_constrained(self):
        from ick.spine import assign_resident
        self.assertEqual(assign_resident([255]*8,10,20)['mask'],255)
        self.assertEqual(assign_resident([1,20],10,20)['lanes'],[0,4])
        self.assertIsNone(assign_resident([3,3,3],1,1))
        for x in ([],[0],[256],[True],[1]*9):
            with self.assertRaises(ValueError):
                assign_resident(x,1,1)
        with self.assertRaises(ValueError):
            assign_resident([1],1,float('nan'))
