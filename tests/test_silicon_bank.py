"""Offline invariants for the PDK bank. No PDK, OpenROAD or simulator required."""
from copy import deepcopy
import json
import unittest

from tools.silicon_bank import OUT, spef_caps, verify
from tools.silicon_bank_power import waveform


class BankEvidence(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.evidence = json.loads(OUT.read_text())

    def test_report(self):
        self.assertTrue(verify(self.evidence))

    def test_reject_stale_or_corrupt_evidence(self):
        for path, value in (
            (("timing","fast","voltage_logicC_sramC"),[1.32,-40,-40]),
            (("timing","slow","hold","slack_ns"),-.001),
            (("timing","slow","setup","groups","sram_read","endpoints"),63),
            (("macro_pg","VDDARRAY!","min_via_arrays"),0),
            (("tt_profiles","write","adjusted_estimate_pJ"),72.5565),
            (("tt_profiles","write","dc","VDD","solver","max_kcl_error_A"),.01),
            (("tt_profiles","read","dc","VSS","current_mA"),0),
        ):
            with self.subTest(path=path):
                data=deepcopy(self.evidence)
                field=data["layouts"][0]
                for key in path[:-1]:
                    field=field[key]
                field[path[-1]]=value
                with self.assertRaises(ValueError):
                    verify(data)

    def test_spef(self):
        head="*C_UNIT 1 PF\n*R_UNIT 1 OHM\n*1 addr[0]\n"
        net="*D_NET *1 1e-3\n*CAP\n1 *1 1e-3\n*RES\n1 *1 *2 7\n*END\n"
        self.assertEqual(spef_caps(head+net),{"addr[0]":.001})
        for bad in ((head+net).replace(" PF"," FF"),head+net+net,head+net.replace("*RES","")):
            with self.assertRaises(ValueError):
                spef_caps(bad)

    def test_window(self):
        vcd = """$timescale 1ps $end
$scope module silicon_bank_tb $end
$scope module dut $end
$var wire 64 d rdata [63:0] $end
$scope module u_ram $end
$var wire 1 c A_CLK $end
$var wire 1 w A_WEN $end
$var wire 1 r A_REN $end
$var wire 1 m A_MEN $end
$var wire 64 b A_BM [63:0] $end
$var wire 8 a A_ADDR [7:0] $end
$var wire 64 i A_DIN [63:0] $end
$var wire 64 o A_DOUT [63:0] $end
$upscope $end
$upscope $end
$upscope $end
$enddefinitions $end
#0
0c
0w
0r
0m
b0 a
b0 i
b0 o
b0 d
b""" + "1"*64 + " b\n"
        vcd += "".join(f"#{3000*i}\n{i%2}c\n" for i in range(1,513))
        self.assertEqual(waveform(vcd,"idle")["A_CLK"][0,1],256)
        for bad in (vcd.replace("0w","xw"),vcd.replace("b0 o","bx o"),vcd[:-10]):
            with self.assertRaises(ValueError):
                waveform(bad,"idle")


if __name__=="__main__":
    unittest.main()
