"""SAT induction for both direct and registered eight-cluster flow control."""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
EDA = Path(os.environ.get('EDA_ROOT', ROOT/'build/eda/usr')).resolve()
RTL = 'rtl/ick_shared_flow.sv'
PROPERTIES = 'formal/shared_properties.sv'
TB = 'tests/shared_formal_tb.sv'
INVARIANTS = ('reset_ok', 'counts_ok', 'issue_ok', 'order_ok', 'aligned_ok',
              'hold_ok', 'delivery_ok', 'barrier_ok', 'progress_ok')


def executable(name):
    local = EDA/'bin'/name
    return str(local) if local.is_file() else name


def run(command):
    p = subprocess.run(command, cwd=ROOT, text=True, timeout=120, stdout=subprocess.PIPE,
                       stderr=subprocess.STDOUT)
    if p.returncode:
        raise RuntimeError(p.stdout[-5000:])
    return p.stdout


def sat(yosys, relay, query):
    commands = [f'read_verilog -sv {RTL}', f'chparam -set N 8 -set RELAY {relay} ick_shared_flow',
                'expose ick_shared_flow/w:fetch ick_shared_flow/w:drained ick_shared_flow/w:loaded']
    if relay:
        commands += ['cd ick_shared_flow', 'rename piped.pending pending', 'cd ..',
                     'expose ick_shared_flow/w:pending']
    commands += [('read_verilog -sv -DRELAY ' if relay else 'read_verilog -sv ')+PROPERTIES,
                 'prep -top shared_properties -flatten', 'check -assert', query]
    return run([yosys, '-Q', '-T', '-p', '; '.join(commands)])


def proof(yosys, relay):
    log = sat(yosys, relay, 'sat -seq 1 -tempinduct -maxsteps 3 -verify -set contract 1 '
              '-prove ok 1 -show-outputs -show started,old_run,na,nw,ns,loaded,drained,'
              'seen,pending,fetch,step,run')
    lengths = re.findall(r'Base case for induction length (\d+) proven', log)
    if not lengths or 'Induction step proven: SUCCESS!' not in log:
        raise RuntimeError('incomplete induction')
    return dict(method='Yosys SAT temporal induction', induction_length=int(lengths[-1]),
                base_case='pass', induction_step='pass', unbounded_safety=True,
                enabled='after synchronous active-low reset', invariants=INVARIANTS,
                input_assumptions=['run implies rst_n and a nonempty membership mask',
                                   'mask stable on successive run cycles, including wave boundaries'])


def witness(yosys, relay):
    # A separate existence query. Cycles 9..13 inject artificial last-row
    # events without data. End-to-end wave lengths are checked in Icarus.
    query = ['sat -seq 16 -set contract 1 -set rst_n 1 -set run 1 -set allow_read 1 '
             '-set members 255 -set can_take 255 -set produced 0 -set last_row 0 -set sink_ready 0']
    events = {}
    def at(i, **conditions):
        events[str(i)] = conditions
        for name, value in conditions.items():
            query.append(f'-set-at {i} {name} {value}')
    at(1, run=0, rst_n=0)
    at(2, started=1, a_read=1, w_read=1-relay, step=0)
    at(3, a_read=1, w_read=1, step=1-relay)
    for i in (4, 5):
        at(i, can_take=127, pending=relay, loaded=1, seq_out=1-relay,
           advance=0, step=0, w_read=0, a_read=0)
    at(6, allow_read=0, step=1, seq_out=1-relay, a_read=0, w_read=relay)
    at(7, a_read=1, w_read=1-relay, step=relay)
    at(8, run=0, step=0, a_read=0, w_read=0)
    for i, ready, valid, take, done in [(9, 127, 129, 1, 0), (10, 127, 128, 0, 0),
                                        (11, 0, 128, 0, 0), (12, 255, 128, 128, 1),
                                        (13, 1, 129, 1, 0)]:
        at(i, members=129, allow_read=0, produced=255, last_row=255, sink_ready=ready,
           valid=valid, take=take, wave_done=done)
    at(14, run=0, wave_done=0, valid=0)
    at(15, a_read=1, a_addr=0)
    at(16, run=0, rst_n=0, valid=0, a_read=0, w_read=0, step=0)
    query.append('-show started,na,nw,ns,a_read,w_read,step,valid,take,wave_done')
    if 'SAT solving finished - model found:' not in sat(yosys, relay, ' '.join(query)):
        raise RuntimeError('shared-flow witness unreachable')
    return dict(method='Independent SAT existence query', steps=16, reachable=True,
                overrides=events, artificial_last_row_cycles=[9, 10, 11, 12, 13])


def simulation(relay):
    local = EDA/'lib/x86_64-linux-gnu/ivl'
    ivl = os.environ.get('IVL_DIR') or (str(local) if local.is_dir() else None)
    cc = [executable('iverilog')]+(['-B', ivl] if ivl else [])
    sim = [executable('vvp')]+(['-M', ivl] if ivl else [])
    with TemporaryDirectory(prefix='shared-flow-') as tmp:
        binary = Path(tmp)/'sim'
        run(cc+['-g2012', '-s', 'shared_formal_tb', f'-Pshared_formal_tb.RELAY={relay}',
                '-o', binary, RTL, TB])
        log = run(sim+[binary])
    match = re.search(r'^FLOW (\d+) (\d+) (\d+) (\d+) (\d+) (\d+)$', log, flags=re.M)
    if not match:
        raise RuntimeError('missing flow simulation result')
    mode, steps, rows, completions, stalls, blocked = map(int, match.groups())
    if (mode, steps, rows, completions) != (relay, 12288, 288, 3) or min(stalls, blocked) <= 0:
        raise RuntimeError('incomplete flow coverage')
    return dict(tool=run(cc+['-V']).splitlines()[0], completed_waves=completions,
                mask_per_wave=[255, 255, 129], accepted_rows=rows,
                checked_steps_in_completed_waves=steps, input_stall_cycles=stalls,
                output_blocked_cycles=blocked, interrupted_waves=2)


def fingerprints():
    return {name: sha256((ROOT/name).read_bytes()).hexdigest()
            for name in (RTL, PROPERTIES, TB, 'tools/shared_formal.py')}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--yosys', default=executable('yosys'))
    parser.add_argument('--out', type=Path, default=ROOT/'results/shared_formal.json')
    args = parser.parse_args()
    source = fingerprints()
    modes = [dict(relay=r, safety=proof(args.yosys, r), sat_witness=witness(args.yosys, r),
                  simulation=simulation(r)) for r in (0, 1)]
    if source != fingerprints():
        raise RuntimeError('inputs changed during proof')
    result = dict(yosys=run([args.yosys, '-V']).strip(), sha256=source, clusters=8,
                  runs=modes, boundary='ick_shared_flow, one-cycle held-response address tags',
                  excludes=['memory contents, projection math and physical timing',
                            'producer stability and last-row legality',
                            'unconditional liveness, group-commit wrapper and CDC'])
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, indent=2)+'\n')
    for mode in modes:
        print('PASS relay', mode['relay'], 'induction length', mode['safety']['induction_length'],
              'witness steps', mode['sat_witness']['steps'], 'waves', mode['simulation']['completed_waves'])


if __name__ == '__main__':
    main()
