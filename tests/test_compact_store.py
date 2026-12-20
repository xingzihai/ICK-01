"""Compact store stimulus and activity checks without SRAM or model files."""
from collections import Counter
import json
import re
import unittest

import numpy as np

from tools.compact_store import BUILD, LIB, MEMDIR, SMALL, WIDE, lines, monitor, validate


class CompactStoreTest(unittest.TestCase):
    def test_per_token_word_order_and_scale_reuse(self):
        rng = np.random.default_rng(700)
        a = rng.integers(-128,128,(32,32,128),dtype='i1')
        t = rng.uniform(1e-9,1.0,(32,32)).astype('<f4')
        data = list(lines(a,t))
        self.assertEqual(len(data),1024)
        for addr,word in enumerate(data):
            wave,index = divmod(addr,256)
            group,beat = divmod(index,8)
            expected = bytes.fromhex(word)[::-1]
            self.assertEqual(len(expected),160)
            for lane in range(8):
                token = 8*wave+lane
                self.assertEqual(expected[16*lane:16*lane+16],
                                 a[token,group,16*beat:16*beat+16].tobytes())
                self.assertEqual(expected[128+4*lane:132+4*lane],t[token,group].tobytes())

    def test_macro_probes(self):
        for narrow,width in ((False,8),(True,64)):
            for gate in (False,True):
                taps = list(monitor(narrow,gate))
                self.assertEqual(len(taps),width+1)
                for i,row in enumerate(taps[:-1]):
                    self.assertIn(f'ce[{i}]',row)
                    self.assertIn(f'we[{i}]',row)
                    self.assertEqual('\\' in row,gate)
                    side = 'code_ram' if narrow else ('code_lo' if i<4 else 'code_hi')
                    self.assertIn(side,row)
                self.assertIn('dut.scale_ram.ce_in',taps[-1])

    def test_incomplete_or_wrong_evidence_rejected(self):
        wide = 'RESULT 22886 16384 1024 22626 16 65536 4096 2048 128 32768 32768'
        narrow = 'RESULT 22886 16384 1024 22626 16 1048576 65536 2048 128 0 0'
        self.assertEqual(validate(wide,'wide')['bank1_reads'],32768)
        self.assertEqual(validate(narrow,'narrow')['code_macro_reads'],1048576)
        for log in (narrow,wide+'\n'+wide,'',wide.replace('16384','16383'),
                    wide.replace('2048','4096'),wide.replace('32768 32768','32769 32767'),
                    wide.replace('22626','17000'),wide.replace(' 16 ',' 15 ')):
            with self.assertRaises(ValueError):
                validate(log,'wide')

    def test_mapped_macro_input_overload(self):
        """Macro pins alone give a conservative lower bound on net load."""
        paths = [BUILD/layout/'mapped.json' for layout in ('wide','narrow')]
        libs = [MEMDIR/(name+'.lib') for name in (WIDE,SMALL)]
        if not all(p.is_file() for p in [LIB,*paths,*libs]):
            self.skipTest('needs mapped store and Liberty inputs')
        limits = {}
        for item in re.split(r'(?m)^\s*cell\s*\(',LIB.read_text())[1:]:
            kind = item.split(')')[0].strip()
            for block in re.split(r'(?m)^\s*pin\s*\(',item)[1:]:
                match = re.search(r'\bmax_capacitance\s*:\s*([.0-9]+)',block)
                if match:
                    limits[kind,block.split(')')[0].strip()] = float(match[1])
        inputs = ('addr_in','we_in','ce_in')
        for path in libs:
            for pin in inputs:
                value = re.search(r'\('+pin+r'\)\s*\{[^}]*?\bcapacitance\s*:\s*([.0-9]+)',
                                  path.read_text())
                self.assertEqual(float(value[1]),5.0)
        for index,path in enumerate(paths):
            cells = json.loads(path.read_text())['modules']['ick_compact_store']['cells'].values()
            drivers = {bit:limits[c['type'],pin] for c in cells
                       for pin,bits in c['connections'].items() if (c['type'],pin) in limits
                       for bit in bits}
            overload = {}
            for pin in inputs:
                counts = Counter(bit for c in cells if c['type'] in (SMALL,WIDE)
                                 for bit in c['connections'][pin] if isinstance(bit,int))
                overload[pin] = sum(5*n>drivers[bit] for bit,n in counts.items())
                if pin=='addr_in':
                    self.assertEqual(5*max(counts.values()),(45,325)[index])
            self.assertEqual([overload[p] for p in inputs],([0,0,0],[8,1,1])[index])


if __name__=='__main__':
    unittest.main()
