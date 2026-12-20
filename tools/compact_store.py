"""Verify and compare one-wave activation stores with the v0.6 SRAM baseline."""
import argparse
from collections import Counter
import json
import os
from pathlib import Path
import re
import subprocess

from .array_map import ABC, CONSTR, LIB_SHA, MACROS
from .shared_common import ROOT, OUT, digest, run, verilator, write
from .shared_fixtures import load, OUT as FIXTURE, REPORT as FIXTURE_REPORT
from .shared_map import cell_areas

BUILD = ROOT/'build/compact/store'
RTL = ROOT/'rtl/ick_compact_store.sv'
BASE = ROOT/'rtl/ick_activation_store.sv'
SRAM = ROOT/'rtl/array_sram.sv'
TB = ROOT/'tests/compact_store_tb.sv'
LIB = ROOT/'build/pe/deps/verified.lib'
MEMDIR = ROOT/'build/array/lib'
WIDE = 'fakeram45_128x256'
SMALL = 'fakeram45_256x16'
TALL = 'fakeram45_1024x32'
EXPECTED = {'baseline': {TALL: 32, WIDE: 1}, 'wide': {WIDE: 9}, 'narrow': {SMALL: 64, WIDE: 1}}
CAPACITY = {WIDE: 4096, SMALL: 512, TALL: 4096}
FIELDS = ('cycles reads writes checked_outputs fault_injections code_macro_reads code_macro_writes '
          'scale_macro_reads scale_macro_writes bank0_reads bank1_reads').split()


def sources():
    files = [RTL, BASE, SRAM, TB, Path(__file__), FIXTURE_REPORT, ROOT/'tools/shared_fixtures.py',
             ROOT/'tools/shared_map.py', ROOT/'tools/pe_synth.py']
    return {str(p.relative_to(ROOT)): digest(p) for p in files}


def lines(a,t):
    """Each beat carries the expected full output, including held scales."""
    for wave in range(4):
        sl = slice(8*wave,8*(wave+1))
        for g in range(32):
            for beat in range(8):
                word = a[sl,g,16*beat:16*(beat+1)].tobytes()+t[sl,g].tobytes()
                if len(word)!=160:
                    raise ValueError('wrong A data layout')
                yield word[::-1].hex()+'\n'


def map_design(name,lib,areas):
    directory = BUILD/name
    directory.mkdir(parents=True,exist_ok=True)
    old = name=='baseline'
    src = BASE if old else RTL
    top = src.stem
    (directory/'abc.constr').write_text(CONSTR)
    (directory/'map.abc').write_text(ABC+'\n')
    flow = ['read_verilog -sv -DICK_ARRAY_MACROS '+
            ' '.join(f'"{os.path.relpath(f,directory)}"' for f in (SRAM,src))]
    if not old:
        flow.append(f'chparam -set NARROW {int(name=="narrow")} {top}')
    flow.extend([f'synth -top {top} -run :fine','opt -fast -full','memory_map','opt -full',
                 'techmap','opt -fast','check -assert','select -assert-none t:$mem_v2',
                 f'dfflibmap -liberty "{lib}"', f'abc -script map.abc -liberty "{lib}" -constr abc.constr',
                 'clean',f'stat -liberty "{lib}"','write_json mapped.json',
                 'write_verilog -noattr -noexpr -nohex -nodec netlist.v'])
    (directory/'map.ys').write_text('\n'.join(flow)+'\n')
    run(['yosys','-ql','map.log','map.ys'],directory)
    mod = json.loads((directory/'mapped.json').read_bytes())['modules'][top]
    counts = Counter(c['type'] for c in mod['cells'].values())
    macros = {k:v for k,v in counts.items() if k in MACROS}
    if macros!=EXPECTED[name]:
        raise ValueError('wrong macro count '+str(macros))
    logic = sum(areas[k]*v for k,v in counts.items() if k not in macros)
    macro = sum(areas[k]*v for k,v in macros.items())
    check = float(re.findall(r'Chip area for module .*?:\s*([0-9.]+)',(directory/'map.log').read_text())[-1])
    if abs(check-logic)>.01:
        raise ValueError('logic area mismatch')
    physical = sum(CAPACITY[k]*v for k,v in macros.items())
    ports = [(k,v['direction'],len(v['bits'])) for k,v in mod['ports'].items()]
    result = dict(layout=name,logical_B=135168 if old else 33792,physical_B=physical,
                  macro_count=sum(macros.values()),macro_cells=macros,logic_um2=round(logic,3),
                  macro_um2=round(macro,3),total_um2=round(macro+logic,3),
                  mapped_sha256=digest(directory/'mapped.json'),netlist_sha256=digest(directory/'netlist.v'),
                  cell_counts=dict(sorted(counts.items())))
    return result,ports


def monitor(narrow,gate):
    refs = ([f'narrow.slice[{i}].code_ram' for i in range(64)] if narrow else
            [f'wide.slice[{i}].code_{side}' for side in ('lo','hi') for i in range(4)])
    for i,name in enumerate(refs):
        ref = '\\'+name+' ' if gate else name
        yield f'assign ce[{i}]=dut.{ref}.ce_in; assign we[{i}]=dut.{ref}.we_in;\n'
    yield 'assign se=dut.scale_ram.ce_in; assign sw=dut.scale_ram.we_in;\n'


def validate(log,layout):
    line, = [s for s in log.splitlines() if s.startswith('RESULT ')]
    record = dict(zip(FIELDS,map(int,line.split()[1:]),strict=True))
    if (record['reads']!=16384 or record['writes']!=1024 or record['fault_injections']!=16 or
            record['checked_outputs']<16384+7*256+32+256):
        raise ValueError('incomplete protocol regression')
    programmed = layout!='behavioral'
    factor = {'behavioral':0,'wide':4,'narrow':64}[layout]
    half = 32768 if layout=='wide' else 0
    expected = [factor*16384,factor*1024,2048*int(programmed),128*int(programmed),half,half]
    if [record[k] for k in FIELDS[5:]]!=expected:
        raise ValueError('macro activity mismatch')
    if not programmed:
        return {k:record[k] for k in FIELDS[:5]}
    return record


def simulate(layout,gate=False):
    narrow = int(layout=='narrow')
    macro = layout!='behavioral'
    directory = BUILD/layout
    (directory/'monitor.vh').write_text(''.join(monitor(narrow,gate)))
    defs = ['-DICK_ARRAY_MACROS'] if macro else []
    files = [SRAM, RTL]
    if gate:
        defs.append('-DGATE')
        files = [SRAM, BUILD/'cells.v',directory/'netlist.v']
    else:
        exe,env = verilator()
        run([exe,'--lint-only','-Wall','-Wno-DECLFILENAME',*defs,f"-GNARROW=1'b{narrow}",
             '--top-module',RTL.stem,*files],directory,env)
    ivl = os.environ.get('IVL_DIR')
    local = ROOT/'build/eda/usr/lib/x86_64-linux-gnu/ivl'
    if not ivl and local.is_dir() and (ROOT/'build/eda/usr/bin/iverilog').is_file():
        import shutil
        if Path(shutil.which('iverilog')).resolve()==(ROOT/'build/eda/usr/bin/iverilog').resolve():
            ivl = str(local)
    run(['iverilog',*(['-B',ivl] if ivl else []),'-g2012',*defs,'-s',TB.stem,
         f'-P{TB.stem}.NARROW={narrow}','-o','sim',*files,TB],directory)
    log = run(['vvp',*(['-M',ivl] if ivl else []),'sim'],directory)
    (directory/('gate.log' if gate else 'rtl.log')).write_text(log)
    return validate(log,layout)


def compare(lib,memdir):
    start = sources()
    BUILD.mkdir(parents=True,exist_ok=True)
    areas = cell_areas(lib)
    for k,(_,sha) in MACROS.items():
        path = memdir/(k+'.lib')
        if digest(path)!=sha:
            raise ValueError('unexpected SRAM model')
        areas[k] = float(re.search(r'\barea\s*:\s*([0-9.]+)',path.read_text())[1])
    _,_,a,t,_ = load()
    stimuli = ''.join(lines(a,t))
    for name in ('behavioral','wide','narrow'):
        (BUILD/name).mkdir(parents=True,exist_ok=True)
        (BUILD/name/'a.hex').write_text(stimuli)
    behavioral = simulate('behavioral')
    print('behavioral',behavioral,flush=True)
    run(['yosys','-q','-p',f'read_liberty -ignore_miss_func -ignore_miss_dir "{lib}"; '
         'write_verilog -noattr cells.v'],BUILD)
    cases = []
    for name in EXPECTED:
        case,ports = map_design(name,lib,areas)
        if name=='baseline':
            interface = ports
        else:
            if ports!=interface:
                raise ValueError('changed port order, width or direction')
            case['activity'] = simulate(name)
            if {k:case['activity'][k] for k in behavioral}!=behavioral:
                raise ValueError('behavioral and macro coverage differ')
            if simulate(name,True)!=case['activity']:
                raise ValueError('mapped and RTL coverage differ')
            case['mapped_replay_passed'] = True
        cases.append(case)
        print(name,case['total_um2'],flush=True)
    if start!=sources():
        raise RuntimeError('sources changed')
    return dict(source_sha256=start,lib_sha256=LIB_SHA,macro_sha256={k:v[1] for k,v in MACROS.items()},
                yosys=subprocess.check_output(['yosys','-V'],text=True).strip(),
                fixture_sha256=digest(FIXTURE),stimulus_sha256=digest(BUILD/'wide/a.hex'),
                cells_sha256=digest(BUILD/'cells.v'),behavioral=behavioral,
                port_signature_matches=True,profile=dict(tokens=32,fills=4,replays_per_fill=16,
                tail_counts_checked_outside_profile=list(range(1,8))),cases=cases,
                placement=False,production_memory_qualified=False,signoff=False)


if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--lib',type=Path,default=LIB)
    parser.add_argument('--memdir',type=Path,default=MEMDIR)
    args = parser.parse_args()
    write(OUT/'compact_store.json',compare(args.lib.resolve(),args.memdir.resolve()))
