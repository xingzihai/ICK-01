"""Fail closed on missing observations, misclassified timing endpoints and stale mappings."""
import copy
import json
import unittest

from tools.shared_common import OUT
from tools.silicon_report import check_flow, mapped, LOCK, SUMMARY, validate
from tools.silicon_capacity import verify_capacity
from tools.silicon_energy import verify_energy
from tools.silicon_selective import verify_selective
from tools.silicon_delta import verify_delta
from tools.silicon_links import exceptions
from tools.silicon_wbank import verify_wbank


def load(k):
    return json.loads((OUT/('silicon_'+k+'.json')).read_text())


class SiliconTest(unittest.TestCase):
    def test_evidence(self):
        # Report refresh precedes test execution on a rebuilt design.
        data=validate()
        self.assertEqual(data,json.loads(SUMMARY.read_text()))
        self.assertFalse(data['production_qualified'])
        self.assertFalse(data['top_detailed'])
        self.assertEqual(data['matched'],6752)

    def test_macro_cost(self):
        c=load('capacity')
        verify_capacity(c)
        a=c['cases']['current']
        self.assertEqual(a['spare_B'],23*1024)
        self.assertEqual(a['peak_head_with_spare_write'],68)
        c['cases']['split_scale']['macros']-=1
        with self.assertRaises(ValueError): verify_capacity(c)

    def test_endpoint_classification(self):
        body='Warning: There are 2 unconstrained endpoints.\n  tile/ADDR\n  tile/SCE'
        self.assertEqual(exceptions(body,{'tile/SCE':'case_scan_0'})['dynamic'],1)
        with self.assertRaises(ValueError): exceptions(body.replace('ADDR','SCE'),{})

    def test_incomplete_screens(self):
        base=load('flow')
        for key in ('missing_hold','corner_mix','dynamic','underflow','lost_gate','short'):
            trial=copy.deepcopy(base)
            x=trial['layouts']['local']
            typ=x['trial']['pvt']['typ']
            if key=='missing_hold': typ['violations']['min_delay']=0
            if key=='corner_mix': trial['pvt_V_logicC_sramC']['fast'][2]=-40
            if key=='dynamic': typ['unconstrained']['dynamic']=1
            if key=='underflow': x['trial']['routing']['layers']['Metal3']['overflow']-=1
            if key=='lost_gate': x['paths_typ'].pop('gate')
            if key=='short': x['links']['mismatches']=1
            with self.assertRaises(ValueError,msg=key): check_flow(trial,load('map'))

    def test_mapping_lock(self):
        m=load('map')
        l=json.loads(LOCK.read_text())
        capacity=load('capacity')['cases']['current']
        mapped(m,capacity,l)
        m['fabric']['cells']['sg13g2_slgcp_1']-=1
        with self.assertRaises(ValueError): mapped(m,capacity,l)

    def test_slow_corner_control(self):
        report=load('wbank')
        verify_wbank(report)
        report['fixed']['slow_6ns']['setup']['violations']=0
        with self.assertRaises(ValueError): verify_wbank(report)
        flow=load('flow')
        flow['layouts']['local']['refined_paths']['slow'].pop('gate')
        with self.assertRaises(ValueError): check_flow(flow,load('map'))

    def test_read_enable(self):
        s=load('selective')
        verify_selective(s)
        s['cases'][2]['scale_macro_reads']-=512
        with self.assertRaises(ValueError): verify_selective(s)

    def test_energy_scope(self):
        e=load('energy')
        verify_energy(e)
        r=e['corners']['typ']['selective']
        self.assertEqual([x['reads'] for x in r],[8704,16896,25600,33792,42496,50688,59392,67584])
        self.assertAlmostEqual(r[3]['saved_nJ'],1677.232128)
        self.assertEqual(r[7]['saved_nJ'],0)
        e['clock_pJ']['typ']['256x64']['read']+=1
        with self.assertRaises(ValueError): verify_energy(e)

    def test_incremental_area(self):
        d=load('delta')
        verify_delta(d)
        d['delta']['standard_cells']=0
        with self.assertRaises(ValueError): verify_delta(d)


if __name__=='__main__':
    unittest.main()
