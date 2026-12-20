"""Check the optional, one-entry activation DMA source with Icarus."""
from pathlib import Path
import os
import shutil
import subprocess
from tempfile import TemporaryDirectory

from .edge_common import ROOT, OUT, digest
from .shared_common import write

RTL = ROOT/'rtl/ick_edge_source.sv'
TB = ROOT/'tests/edge_source_tb.sv'
FIELDS = ('cycles accepted delivered canceled blocked idle scale_updates '
          'input_data_flips input_scale_flips output_data_flips output_scale_flips '
          'idle_output_flips nonhead_scale_flips').split()


def validate(log):
    modes = {}
    for line in log.splitlines():
        if not line.startswith('SOURCE '):
            continue
        _, name, *values = line.split()
        row = dict(zip(FIELDS, map(int, values), strict=True))
        if (name in modes or min(row.values())<0 or row['idle_output_flips'] or
                row['nonhead_scale_flips'] or row['accepted']!=row['delivered']+row['canceled']):
            raise ValueError('invalid source trace')
        modes[name] = row
    expected = {'full_rate':(256,256,0,32), 'idle':(0,0,0,0),
                'random':(2048,2048,0,256), 'cancel':(2,1,1,2)}
    if set(modes)!=set(expected):
        raise ValueError('missing mode')
    for k, counts in expected.items():
        row = modes[k]
        if tuple(row[x] for x in ('accepted','delivered','canceled','scale_updates'))!=counts:
            raise ValueError('bad DMA count '+k)
    idle = modes['idle']
    if (idle['cycles']!=512 or idle['idle']!=512 or idle['input_data_flips']!=512*1024 or
            idle['input_scale_flips']!=512*256 or idle['output_data_flips'] or idle['output_scale_flips']):
        raise ValueError('bad idle transitions')
    random = modes['random']
    if (modes['full_rate']['cycles']!=257 or modes['full_rate']['blocked'] or
            modes['cancel']['blocked']!=8 or min(random['blocked'],random['idle'])<256 or
            any(not 0<random['output_'+k]<random['input_'+k] for k in ('data_flips','scale_flips'))):
        raise ValueError('insufficient coverage')
    return modes


def report():
    files = (RTL, TB, Path(__file__).resolve())
    source = {str(p.relative_to(ROOT)):digest(p) for p in files}
    usr = ROOT/'build/eda/usr'
    local = usr/'bin/iverilog'
    ivl = Path(shutil.which('iverilog') or local).resolve()
    directory = os.environ.get('IVL_DIR')
    if not directory and ivl==local.resolve():
        directory = str(usr/'lib/x86_64-linux-gnu/ivl')
    vvp = ivl.with_name('vvp')
    with TemporaryDirectory() as temp:
        subprocess.run([ivl, *(['-B',directory] if directory else []), '-g2012',
                        '-s',TB.stem,'-o','sim',RTL,TB],cwd=temp,timeout=60,check=True)
        text = subprocess.check_output([vvp,*(['-M',directory] if directory else []),'sim'],
                                       cwd=temp,timeout=60,text=True)
        version = subprocess.check_output([vvp,'-V'],stderr=subprocess.STDOUT,text=True).splitlines()[0]
    if any(digest(ROOT/k)!=v for k,v in source.items()):
        raise ValueError('source changed')
    return dict(source_sha256=source, simulator=version, modes=validate(text),
                latency_cycles=1, depth=1, included_in_array=False,
                includes_area=False, measured_power=False)


if __name__=='__main__':
    result=report()
    write(OUT/'edge_source.json',result)
    print(result['modes'])
