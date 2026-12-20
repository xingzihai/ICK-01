"""Unbounded safety and a reset-reachable SAT trace for the 32-way multicast."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
import subprocess

ROOT = Path(__file__).resolve().parents[1]
RTL = 'rtl/ick_weight_multicast.sv'
MONITOR = 'formal/multicast_properties.sv'
SETUP = [
    f'read_verilog -sv {RTL}',
    'expose ick_weight_multicast/w:pending ick_weight_multicast/w:slots',
    f'read_verilog -sv {MONITOR}',
    'prep -top multicast_properties -flatten',
    'check -assert',
]


def run(yosys, command):
    result = subprocess.run([yosys, '-Q', '-T', '-p', '; '.join(SETUP + [command])],
                            cwd=ROOT, timeout=120, text=True,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    if result.returncode:
        raise RuntimeError(result.stdout[-5000:])
    return result.stdout


def prove(yosys):
    log = run(yosys, 'sat -seq 1 -tempinduct -maxsteps 3 -verify -prove ok 1 '
              '-show-outputs -show started,fresh,failed,ready_rounds,destination,delivered,'
              'old_blocked,m_ready,m_valid,m_group,s_ready,s_valid,take,busy,rst_n')
    lengths = re.findall(r'Base case for induction length (\d+) proven', log)
    if not lengths or 'Induction step proven: SUCCESS!' not in log:
        raise RuntimeError('missing multicast induction proof')
    return dict(method='Yosys SAT temporal induction', induction_length=int(lengths[-1]),
                base_case='pass', induction_step='pass', unbounded_safety=True,
                enabled='after a synchronous active-low reset', input_assumptions=[],
                invariants=['reset_ok', 'fault_ok', 'delivery_ok', 'order_ok',
                            'payload_ok', 'stall_ok', 'progress_ok'],
                payload_bits=190, recipients=32, group_width=8,
                conditional_progress='Without reset, at most four busy cycles with all '
                                     'eight ready bits high suffice to retire an accepted beat.',
                limits=['No unconditional progress when a recipient stalls indefinitely.',
                        'No cross-beat route, tile framing, checksum or store verification.'])


# Independent SAT query. A null entry is deliberately unconstrained.
FIELDS = ('rst_n', 's_valid', 's_dest', 's_seq', 'm_ready',
          's_ready', 'fault', 'm_group', 'm_valid', 'm_seq')
TRACE = (
    # Full fanout, partial acceptance in group 0, full stall in group 2.
    (0, 0, 0,          0,  0,    0, None, None, 0,    None),
    (1, 1, 0xffffffff, 41, 0xff, 1, 0,    None, 0,    None),
    (1, 1, 0x80000000, 42, 0x55, 0, 0,    0,    0xff, 41),
    (1, 1, 0x80000000, 42, 0xff, 0, 0,    0,    0xaa, 41),
    (1, 1, 0x80000000, 42, 0xff, 0, 0,    1,    0xff, 41),
    (1, 1, 0x80000000, 42, 0x00, 0, 0,    2,    0xff, 41),
    (1, 1, 0x80000000, 42, 0xff, 0, 0,    2,    0xff, 41),
    # Finish 41 while accepting 42, then retire 42 to lane 31 while
    # accepting an invalid zero mask. Fault blocks subsequent traffic.
    (1, 1, 0x80000000, 42, 0xff, 1, 0,    3,    0xff, 41),
    (1, 1, 0,          43, 0x80, 1, 0,    3,    0x80, 42),
    (1, 1, 0x10002800, 44, 0xff, 0, 1,    None, 0,    None),
    (1, 1, 0x10002800, 44, 0xff, 0, 1,    None, 0,    None),
    # Sparse mask skips group 0. Reset cancels the two unserved copies.
    (0, 0, 0,          0,  0,    0, None, None, 0,    None),
    (1, 1, 0x10002800, 44, 0xff, 1, 0,    None, 0,    None),
    (1, 0, 0,          0,  0x08, 0, 0,    1,    0x28, 44),
    (0, 0, 0,          0,  0,    0, None, None, 0,    None),
    (1, 1, 0x00000001, 45, 0xff, 1, 0,    None, 0,    None),
)


def witness(yosys):
    # These constraints are local to the witness, never passed to induction.
    parts = [f'sat -seq {len(TRACE)}',
             "-set s_slot 32'ha6b5495a -set s_epoch 19 -set s_tile 33 -set s_last 0 "
             "-set s_data 96'h123456789abcdef001234567 -set s_scale 16'h3c00 -set s_ok 1"]
    for step, row in enumerate(TRACE, start=1):
        for field, value in zip(FIELDS, row, strict=True):
            if value is not None:
                bits = f"32'h{value:08x}" if field == 's_dest' else str(value)
                parts.append(f'-set-at {step} {field} {bits}')
        parts.append(f'-set-at {step} busy {int(bool(row[8]))}')
    parts.extend(['-set-at 3 started 1', '-show ' + ','.join(FIELDS)])
    if 'SAT solving finished - model found:' not in run(yosys, ' '.join(parts)):
        raise RuntimeError('multicast witness is unreachable')
    return dict(method='independent SAT existence query', steps=len(TRACE), reachable=True,
                fields=FIELDS, constraints=TRACE, null_values='unconstrained',
                events=['32 recipients', 'partial group stall', 'complete group stall',
                        'same-cycle replacement', 'only lane 31', 'sticky zero-mask fault',
                        'sparse route skipping group 0', 'reset while partially delivered'])


def fingerprints():
    return {name: sha256((ROOT/name).read_bytes()).hexdigest()
            for name in (RTL, MONITOR, 'tools/multicast_formal.py')}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    local = ROOT/'build/eda/usr/bin/yosys'
    parser.add_argument('--yosys', default=str(local) if local.exists() else 'yosys')
    parser.add_argument('--out', type=Path, default=ROOT/'results/multicast_formal.json')
    args = parser.parse_args()
    tool = subprocess.check_output([args.yosys, '-V'], text=True, timeout=10).strip()
    source = fingerprints()
    report = dict(yosys=tool, sha256=source, safety=prove(args.yosys),
                  sat_witness=witness(args.yosys))
    if source != fingerprints():
        raise RuntimeError('design or harness changed during verification')
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=2) + '\n')
    print(f"PASS multicast induction length {report['safety']['induction_length']}, "
          f"{len(TRACE)}-step independent SAT witness. {args.out}")


if __name__ == '__main__':
    main()
