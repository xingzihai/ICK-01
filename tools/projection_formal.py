"""Prove the production-width projection controller and check reachable examples."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
import subprocess

ROOT = Path(__file__).resolve().parents[1]
RTL = 'rtl/ick_projection.sv'
PROPERTIES = 'formal/projection_properties.sv'
WITNESS = 'formal/projection_witness.sv'
STEPS = 8290

# Expose inputs in the in-memory design. The control logic, counters, output
# register and complete 16x128 RAM are read from the unmodified RTL.
ABSTRACT = [
    f'read_verilog -sv {RTL}',
    'select -assert-count 1 ick_projection/t:pe04',
    'select -assert-count 1 ick_projection/t:ick_reduce',
    'delete ick_projection/t:pe04 ick_projection/t:ick_reduce',
    'expose -input ick_projection/w:pe_ready ick_projection/w:row_valid '
    'ick_projection/w:row_data ick_projection/w:fp_error',
    'expose ick_projection/w:state ick_projection/w:beat '
    'ick_projection/w:wr_row ick_projection/w:drain_cycles',
]


def run(yosys, commands):
    result = subprocess.run([yosys, '-Q', '-T', '-p', '; '.join(ABSTRACT + commands)],
                            text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            cwd=ROOT, timeout=120)
    if result.returncode:
        raise RuntimeError(result.stdout[-6000:])
    return result.stdout


def prove(yosys):
    log = run(yosys, [
        f'read_verilog -sv {PROPERTIES}',
        'prep -top projection_properties -flatten',
        'select -assert-count 1 t:$mem_v2',
        'memory_map', 'opt_clean', 'check -assert',
        'sat -seq 1 -tempinduct -maxsteps 3 -prove ok 1 -verify -show-outputs '
        '-show dut.state,received,sent,stored,waiting,error,prime,rst_n,started,fresh,stalled',
        # A separate existential query on the same unconstrained harness.
        'sat -seq 4 -set-at 1 rst_n 0 '
        '-set-at 2 rst_n 1 -set-at 2 in_valid 1 -set-at 2 in_ready 1 '
        '-set-at 3 started 1 -set-at 3 rst_n 1 -set-at 3 received 1 '
        '-set-at 3 in_valid 1 -set-at 3 in_ready 1 '
        '-set-at 4 rst_n 1 -set-at 4 fault 3 -show rst_n,started,received,fault,ok',
    ])
    lengths = re.findall(r'Base case for induction length (\d+) proven', log)
    if not lengths or 'Induction step proven: SUCCESS!' not in log:
        raise RuntimeError('missing induction proof')
    if 'SAT solving finished - model found:' not in log:
        raise RuntimeError('no SAT witness for reset, two handshakes and epoch fault')
    return dict(method='Yosys SAT temporal induction', induction_length=int(lengths[-1]),
                base_case='pass', induction_step='pass', unbounded_safety=True,
                enabled='after a synchronous active-low reset',
                free_datapath_inputs=['pe_ready', 'row_valid', 'row_data[127:0]', 'fp_error'],
                input_assumptions=[], invariants=['reset_ok', 'fault_ok', 'counts_ok',
                                                  'ports_ok', 'stall_ok'],
                separate_sat_witness=dict(steps=4, reset_then_two_handshakes_bad_epoch=True))


def witness(yosys):
    log = run(yosys, [
        f'read_verilog -sv {WITNESS}',
        'prep -top projection_witness -flatten', 'check -assert',
        f'sim -clock clk -resetn reset_n -rstlen 1 -n {STEPS} -q -w',
        # sim -w writes the reached state to the netlist. A single SAT
        # check rejects missing and unknown coverage bits in that state.
        'memory_map', 'opt_clean',
        'sat -seq 1 -prove reached 1 -verify -show-outputs -show step',
    ])
    if 'SAT proof finished - no model found: SUCCESS!' not in log:
        raise RuntimeError('incomplete reset-reachable witness')
    return dict(method='Yosys sim -w with SAT check of final flags', cycles=STEPS,
                milestones=['first_input_tail', 'first_row_stalled', 'last_row_stalled',
                            'last_row_sent', 'next_frame_accepted', 'second_input_tail',
                            'timeout_sticky', 'accepted_after_fault_reset'],
                rows_with_correct_test_payload=list(range(16)), faults=list(range(1, 9)))


def fingerprints():
    return {name: sha256((ROOT/name).read_bytes()).hexdigest()
            for name in (RTL, PROPERTIES, WITNESS, 'tools/projection_formal.py')}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    local = ROOT/'build/eda/usr/bin/yosys'
    parser.add_argument('--yosys', default=str(local) if local.exists() else 'yosys')
    parser.add_argument('--out', type=Path, default=ROOT/'results/projection_formal.json')
    args = parser.parse_args()
    tool = subprocess.check_output([args.yosys, '-V'], text=True, timeout=10).strip()
    hashes = fingerprints()
    report = dict(yosys=tool, sha256=hashes, safety=prove(args.yosys),
                  simulation_witness=witness(args.yosys))
    if hashes != fingerprints():
        raise RuntimeError('design or harness changed during proof')
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=2) + '\n')
    print(f"PASS: induction length {report['safety']['induction_length']}, "
          f"4-step SAT witness, {STEPS}-cycle simulation witness. {args.out}")


if __name__ == '__main__':
    main()
