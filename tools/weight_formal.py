"""Prove weight store control with Yosys SAT, then replay a full-RAM witness."""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
EDA = ROOT/'build/eda/usr'
RTL = 'rtl/ick_weight_store.sv'
PROPERTIES = 'formal/weight_properties.sv'
WITNESS = 'formal/weight_witness.sv'


def executable(name):
    local = EDA/'bin'/name
    return str(local) if local.is_file() else name


def run(command):
    result = subprocess.run(command, text=True, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, cwd=ROOT, timeout=120)
    if result.returncode:
        raise RuntimeError(result.stdout[-5000:])
    return result.stdout


def prove(yosys):
    # Before memory_dff the RAM cells have combinational read ports and
    # the clocked output registers are still part of the control logic.
    commands = [
        f'read_verilog -sv {RTL}',
        'proc', 'opt', 'memory_collect', 'select -assert-count 4 t:$mem_v2',
        'expose -evert t:$mem_v2',
        'expose w:valid w:tag0 w:tag1 w:reader w:writer w:cursor',
        f'read_verilog -sv {PROPERTIES}',
        'prep -top weight_properties -flatten', 'check -assert',
        'sat -seq 1 -tempinduct -maxsteps 3 -verify -prove ok 1 -show-outputs '
        '-show started,fresh,n0,n1,owner,held,cursor,valid,w_valid,w_ready,lock_match,'
        'w_fault,fault,next_word,target,rst_n',
        # Independent SAT question, with no constraints passed into the induction.
        'sat -seq 4 -set-at 1 rst_n 0 '
        '-set-at 2 rst_n 1 -set-at 2 w_valid 1 -set-at 2 w_slot 0 '
        '-set-at 3 rst_n 1 -set-at 3 started 1 -set-at 3 n0 1 '
        '-set-at 3 w_valid 1 -set-at 3 w_slot 1 '
        '-set-at 4 rst_n 1 -set-at 4 w_fault 6 -set-at 4 w_ready 0 '
        '-set-at 4 lock_match 0 -show started,n0,w_slot,w_fault,ok',
    ]
    log = run([yosys, '-Q', '-T', '-p', '; '.join(commands)])
    lengths = re.findall(r'Base case for induction length (\d+) proven', log)
    if not lengths or 'Induction step proven: SUCCESS!' not in log:
        raise RuntimeError('missing induction proof')
    if 'SAT solving finished - model found:' not in log:
        raise RuntimeError('no witness for a switch of destination slot')
    return dict(method='Yosys SAT temporal induction', induction_length=int(lengths[-1]),
                base_case='pass', induction_step='pass', unbounded_safety=True,
                enabled='after synchronous active-low reset', input_assumptions=[],
                memory_abstraction='4 externalized RAMs, arbitrary read values, retained output registers',
                invariants=['reset_ok', 'fault_ok', 'directory_ok', 'lock_ok',
                            'arbitration_ok', 'write_ok', 'read_ok'],
                separate_sat_witness=dict(steps=4, reset_then_slot_switch_fault=True))


def witness():
    compiler, runtime = executable('iverilog'), executable('vvp')
    bundled = EDA/'lib/x86_64-linux-gnu/ivl'
    ivl = os.environ.get('IVL_DIR') or (str(bundled) if bundled.is_dir() else None)
    if ivl:
        ivl = str(Path(ivl).resolve())
    cc = [compiler] + (['-B', ivl] if ivl else [])
    sim = [runtime] + (['-M', ivl] if ivl else [])
    with TemporaryDirectory(prefix='ick-weight-witness-') as scratch:
        binary = Path(scratch)/'sim'
        run(cc + ['-g2012', '-DICK_WEIGHT_WITNESS', '-s', 'weight_witness_tb',
                  '-o', binary, RTL, WITNESS])
        log = run(sim + [binary])
    if 'PASS events=ffff faults=7f reads=4096,4096 cycles=16420' not in log:
        raise RuntimeError('missing full-RAM witness\n' + log)
    return dict(method='Icarus Verilog, four concrete RAM arrays', cycles=16420,
                tool=run(cc + ['-V']).splitlines()[0], events=16, faults=list(range(1, 8)),
                checked_weight_and_scale_responses_by_slot=[4096, 4096])


def fingerprints():
    return {f: sha256((ROOT/f).read_bytes()).hexdigest()
            for f in (RTL, PROPERTIES, WITNESS, 'tools/weight_formal.py')}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--yosys', default=executable('yosys'))
    parser.add_argument('--out', type=Path, default=ROOT/'results/weight_formal.json')
    args = parser.parse_args()
    source = fingerprints()
    report = dict(yosys=run([args.yosys, '-V']).strip(), sha256=source,
                  rtl_branch='default inferred RAM', safety=prove(args.yosys),
                  simulation_witness=witness())
    if source != fingerprints():
        raise RuntimeError('design or harness changed during verification')
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=2) + '\n')
    print(f"PASS induction length {report['safety']['induction_length']}, 4-step SAT witness, "
          f"16420 cycles, 8192 reads, 7 faults. {args.out}")


if __name__ == '__main__':
    main()
