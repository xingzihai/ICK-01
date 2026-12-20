"""Check both inferred and macro-backed dual-slot W6 stores."""
import argparse
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import shutil
import tempfile

from .projection_rtl import ROOT, run, verilator


TOP = 'ick_weight_store'
RTL = ROOT / 'rtl/ick_weight_store.sv'
LIB = ROOT / 'rtl/array_sram.sv'
TB = ROOT / 'tests/weight_store_tb.sv'
FAULTS = ['NONE', 'BAD_SEQ', 'BAD_LAST', 'BAD_EPOCH', 'BAD_SCALE',
          'BAD_TILE', 'BAD_SLOT', 'BAD_CHECK']
COUNTERS = ['cycles', 'commits', 'grants', 'weight_reads', 'scale_reads', 'held_output_cycles',
            'concurrent_read_write_cycles', 'blocked_fill_cycles', 'reads_after_fault', 'fault_cases']


def simulate(path, macro, compiler, runtime):
    extra = ['-DICK_ARRAY_MACROS', LIB] if macro else []
    run(compiler + ['-g2012', '-Wall', '-s', TB.stem, '-o', 'sim', *extra, RTL, TB], path)
    log = run(runtime + ['sim'], path)
    rows = [line.split() for line in log.splitlines()]
    summary = [row[1:] for row in rows if row[:1] == ['PASS']]
    if len(summary) != 1 or len(summary[0]) != len(COUNTERS):
        raise ValueError(log)
    coverage = dict(zip(COUNTERS, map(int, summary[0])))
    events = []
    for row in rows:
        if row[:1] == ['FAULT']:
            _, code, beat, arg, reader = row
            event = dict(fault=FAULTS[int(code)], beat=int(beat), reader_slot=int(reader))
            if code == '4':
                event['scale_bits'] = '0x' + arg
            if code == '1':
                event['received_seq'] = int(arg, 16)
            events.append(event)
    counts = Counter(item['fault'] for item in events)
    if ([counts[name] for name in FAULTS[1:]] != [2, 2, 1, 8, 1, 1, 1]
            or coverage['fault_cases'] != len(events) or coverage['reads_after_fault'] != 40*len(events)
            or coverage['concurrent_read_write_cycles'] < 8191 or coverage['blocked_fill_cycles'] != 4097):
        raise ValueError(f'incomplete coverage\n{log}')
    return dict(coverage=coverage, injected_faults=events)


def synth(path, macro):
    extra = f'-DICK_ARRAY_MACROS -DSYNTHESIS "{LIB}"' if macro else ''
    flow = [f'read_verilog -sv {extra} "{RTL}"', f'hierarchy -check -top {TOP}',
            'proc', 'opt', 'memory -nomap', 'opt', 'check -assert', 'stat', 'write_json store.json']
    run(['yosys', '-ql', 'run.log', '-p', '; '.join(flow)], path)
    cells = json.loads((path / 'store.json').read_text())['modules'][TOP]['cells']
    ff = sum(int(c['parameters']['WIDTH'], 2) for c in cells.values() if 'dff' in c['type'])
    macros = Counter(c['type'] for c in cells.values() if c['type'].startswith('fakeram'))
    memories = {}
    for name, cell in cells.items():
        if cell['type'] == '$mem_v2':
            size, width, *ports = [int(cell['parameters'][p], 2) for p in
                                   ('SIZE', 'WIDTH', 'RD_PORTS', 'WR_PORTS', 'RD_CLK_ENABLE', 'WR_CLK_ENABLE')]
            if ports != [1, 1, 1, 1]:
                raise ValueError(f'{name} unexpected ports {ports}')
            memories[name] = [size, width]
    if macro:
        if memories or macros != {'fakeram45_1024x32': 24, 'fakeram45_256x16': 4}:
            raise ValueError(f'wrong SRAM instances {macros}, {memories}')
        bits = macros['fakeram45_1024x32']*1024*32 + macros['fakeram45_256x16']*256*16
    else:
        expected = {f'bank[{b}].{name}': shape for b in (0, 1) for name, shape in
                    [('weights', [4096, 96]), ('scales', [512, 16])]}
        if macros or memories != expected:
            raise ValueError(f'wrong inferred memories {memories}')
        bits = sum(depth*width for depth, width in memories.values())
    if bits != 2*401408 or ff >= 512:
        raise ValueError(f'check SRAM inference, memory bits={bits}, flip-flops={ff}')
    return dict(memory_bits=bits, flip_flop_bits=ff, **({'blackboxes': macros} if macro else
                {'synchronous_memories_depth_width': memories}))


def check():
    ivl = os.environ.get('IVL_DIR')
    compiler = ['iverilog'] + (['-B', ivl] if ivl else [])
    runtime = ['vvp'] + (['-M', ivl] if ivl else [])
    lint, env = verilator()
    report = dict(source_sha256={str(p.relative_to(ROOT)): hashlib.sha256(p.read_bytes()).hexdigest()
                                 for p in (RTL, LIB, TB, Path(__file__).resolve())})
    with tempfile.TemporaryDirectory(prefix='ick-store-') as scratch:
        path = Path(scratch)
        report['versions'] = dict(iverilog=run(compiler + ['-V'], path).splitlines()[0],
                                  verilator=run([lint, '--version'], path, env).strip(),
                                  yosys=run(['yosys', '-V'], path).strip())
        for name, macro in [('inferred', False), ('macro', True)]:
            sources = ['-DICK_ARRAY_MACROS', RTL, '-v', LIB] if macro else [RTL]
            run([lint, '--lint-only', '-Wall', '--top-module', TOP, *sources], path, env)
            trace = simulate(path, macro, compiler, runtime)
            if macro and trace != report['simulation']:
                raise ValueError('macro and inferred regression results differ')
            report['simulation'] = trace
            report[name] = dict(lint='passed', simulation='passed', synthesis=synth(path, macro))
    return report


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, default=ROOT / 'results/weight_store.json')
    args = parser.parse_args()
    eda = Path(os.environ.get('EDA_ROOT', ROOT / 'build/eda/usr')).resolve()
    if not shutil.which('iverilog') and (eda / 'bin/iverilog').exists():
        os.environ['PATH'] = str(eda / 'bin') + os.pathsep + os.environ['PATH']
        os.environ.setdefault('IVL_DIR', str(eda / 'lib/x86_64-linux-gnu/ivl'))
    result = check()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2) + '\n')
    print(result['simulation']['coverage'])
    print(args.output)
