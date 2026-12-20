"""Logic complexity comparison without PDK, ABC or timing claims."""
from pathlib import Path
import json
import tempfile
import subprocess
from collections import Counter

ROOT=Path(__file__).resolve().parents[1]


def count(bits):
    with tempfile.TemporaryDirectory() as folder:
        script = (f'read_verilog -sv "{ROOT}/rtl/w4a8_group.sv"; '
                  f'chparam -set W_BITS {bits} w4a8_group; '
                  'synth -top w4a8_group -noabc; check -assert; write_json generic.json')
        subprocess.run(['yosys','-q','-p',script],cwd=folder,check=True,timeout=90)
        cells = json.loads((Path(folder)/'generic.json').read_text())['modules']['w4a8_group']['cells']
        counts = Counter(v['type'] for v in cells.values())
        return dict(total=len(cells),by_type=dict(sorted(counts.items())))


if __name__=='__main__':
    a,b = count(4),count(6)
    print(json.dumps(dict(flow='yosys synth -noabc, unweighted generic cells, one row',
               version=subprocess.check_output(['yosys','-V'],text=True).strip(),
               w4=a,w6=b,ratio=b['total']/a['total']),indent=2))
