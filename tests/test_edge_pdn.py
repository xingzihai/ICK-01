"""Small synthetic PG grids for the nine-bank OpenROAD DEF audit."""
import io
import json
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from tools.edge_pdn import inspect,main


LEF="""MACRO memory
  SIZE 2.000 BY 1.500 ;
  PIN VDD
    DIRECTION INOUT ;
    USE POWER ;
    PORT
      LAYER metal4 ;
      RECT 0.45 0.10 0.55 1.40 ;
    END
  END VDD
  PIN VSS
    DIRECTION INOUT ;
    USE GROUND ;
    PORT
      LAYER metal4 ;
      RECT 0.95 0.10 1.05 1.40 ;
    END
  END VSS
END memory
"""


def design():
    lines=['UNITS DISTANCE MICRONS 2000 ;','VIAS 6 ;']
    for i in range(1,7):
        lines.append(f'  - via{i}_0 + VIARULE Via{i}Array-0 + CUTSIZE 20 20'
                     f' + LAYERS metal{i} via{i} metal{i+1} + CUTSPACING 20 20'
                     ' + ENCLOSURE 0 0 0 0 ;')
    lines.extend(['END VIAS','COMPONENTS 9 ;'])
    for i in range(9):
        lines.append(f'  - mem_{i} memory + FIXED ( {3000+5000*i} 1000 ) N ;')
    lines.extend(['END COMPONENTS','SPECIALNETS 2 ;'])
    for idx,(net,use) in enumerate((('VDD','POWER'),('VSS','GROUND'))):
        x=1000+1000*idx
        y=200+300*idx
        z=3000+400*idx
        lines.extend([f'  - {net} ( * {net} ) + USE {use}',
                      f'    + ROUTED metal1 100 + SHAPE FOLLOWPIN ( 200 {y} ) ( 50000 {y} )',
                      f'    NEW metal4 100 + SHAPE STRIPE ( {x} 100 ) ( {x} 3700 )',
                      f'    NEW metal7 100 + SHAPE STRIPE ( 200 {z} ) ( 50000 {z} )'])
        for l in range(1,7):
            for u in ([x] if l<4 else [x]+[x+3000+5000*i for i in range(9)]):
                lines.append(f'    NEW metal{l} 0 + SHAPE STRIPE ( {u} {y if l<4 else z} ) via{l}_0')
        lines[-1]+=' ;'
    return '\n'.join(lines+['END SPECIALNETS',''])


class EdgePdnTest(unittest.TestCase):
    def test_cli_and_hashes(self):
        with TemporaryDirectory() as tmp:
            de,le,out=[Path(tmp)/f for f in ('placed.def','macro.lef','report.json')]
            de.write_text(design())
            le.write_text(LEF)
            with patch('sys.argv',['edge_pdn','--def',str(de),'--lef',str(le),'--out',str(out)]), redirect_stdout(io.StringIO()):
                main()
            result=json.loads(out.read_text())
        self.assertTrue(result['connected'])
        self.assertFalse(result['signoff'])
        self.assertEqual(result['macro_count'],9)
        self.assertEqual(len(result['def_sha256']),64)
        for net in result['rails'].values():
            self.assertEqual(net['macro_stack_histogram'],{'1':9})
            self.assertEqual((net['segments'],net['via_stacks'],net['components']),(12,11,1))

    def test_floating_macro_stripe(self):
        src='\n'.join(s for s in design().splitlines() if '( 4000 3000 )' not in s)
        result=inspect(src,LEF)
        self.assertFalse(result['connected'])
        self.assertEqual(result['rails']['VDD']['components'],2)
        self.assertEqual(result['rails']['VDD']['macro_min_stacks'],0)

    def test_unlanded_or_partial_stack(self):
        src=design()
        with self.assertRaisesRegex(ValueError,'broken via stack'):
            inspect(src.replace('    NEW metal2 0 + SHAPE STRIPE ( 1000 200 ) via2_0\n',''),LEF)
        with self.assertRaisesRegex(ValueError,'unique rail landings'):
            inspect(src.replace('( 1000 200 )','( 1300 200 )'),LEF)

    def test_polarity_and_short(self):
        with self.assertRaisesRegex(ValueError,'contact on metal4'):
            inspect(design().replace('( 2000 ','( 1070 '),LEF)
        with self.assertRaisesRegex(ValueError,'global connection'):
            inspect(design().replace('( * VSS )','( * VDD )'),LEF)
        with self.assertRaisesRegex(ValueError,'macro supply pin'):
            inspect(design(),LEF.replace('USE POWER','USE GROUND'))

    def test_moved_or_duplicate_macro(self):
        with self.assertRaisesRegex(ValueError,'macro overlap'):
            inspect(design().replace('( 8000 1000 )','( 3000 1000 )'),LEF)
        with self.assertRaisesRegex(ValueError,'macro inventory'):
            inspect(design().replace('mem_5 memory','mem_5 other'),LEF)
