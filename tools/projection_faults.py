"""Inject malformed tiles, arithmetic faults and reset events with Icarus."""
import argparse
from collections import Counter
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile


ROOT = Path(__file__).resolve().parents[1]
RTL = ['w4a8_group', 'pe04', 'ick_dot_scale', 'ick_fmul', 'ick_fadd', 'ick_reduce', 'ick_projection']
FILES = [ROOT / f'rtl/{name}.sv' for name in RTL] + [ROOT / 'tests/projection_fault_tb.sv']
FAULTS = ['NONE', 'BAD_SEQ', 'BAD_LAST', 'BAD_EPOCH', 'BAD_W', 'BAD_A',
          'NONFINITE', 'BAD_ROW', 'DRAIN_TIMEOUT']


@dataclass(frozen=True)
class Case:
    name: str
    mode: int
    code: int
    beat: int = 0
    lane: int = 0
    bits: int = 0

    def record(self):
        return f'{self.mode} {self.beat} {self.lane} {self.bits:08x} {self.code}\n'


def cases():
    yield Case('skip_sequence', 1, 1, 27, bits=28)
    yield Case('repeat_sequence', 1, 1, 75, bits=74)
    yield Case('early_last', 2, 2, 41)
    yield Case('missing_last', 2, 2, 4095)
    yield Case('switch_epoch_mid_tile', 3, 3, 2049, bits=0x80000000)
    yield Case('switch_epoch_final_beat', 3, 3, 4095, bits=1)
    invalid = [
        ('positive_zero', 0x0000, 0x00000000),
        ('negative_zero', 0x8000, 0x80000000),
        ('negative_one', 0xbc00, 0xbf800000),
        ('negative_subnormal', 0x8001, 0x80000001),
        ('positive_inf', 0x7c00, 0x7f800000),
        ('negative_inf', 0xfc00, 0xff800000),
        ('quiet_nan', 0x7e00, 0x7fc00000),
        ('signaling_nan', 0x7c01, 0x7f800001),
    ]
    for i, (label, half, single) in enumerate(invalid):
        yield Case(f'weight_{label}', 4, 4, 8*i, bits=half)
        for lane in range(4):
            yield Case(f'activation{lane}_{label}', 5, 5, 8*i, lane, single)
    # Last head of the last row, with all earlier rows already buffered.
    yield Case('last_head_weight_nan', 4, 4, 4088, bits=0x7e00)
    yield Case('last_head_activation3_zero', 5, 5, 4088, 3, 0)
    for lane in range(4):
        yield Case(f'mul_overflow_lane{lane}', 6, 6, 0, lane)
        yield Case(f'add_overflow_lane{lane}', 7, 6, 0, lane)
    yield Case('mul_overflow_final_lane', 6, 6, 4088, 3)
    yield Case('add_overflow_final_lane', 7, 6, 4080, 3)
    yield Case('extra_row', 8, 7, 8)
    yield Case('missing_first_row', 9, 7, 255)
    yield Case('missing_final_row', 10, 8)
    yield Case('reset_partial_load', 11, 0, 321)
    yield Case('reset_in_drain', 12, 0)
    yield Case('reset_blocked_send', 13, 0)


def verify(case, i, line):
    index, code, accepted, wr_row, drain, sticky, held, recovered = map(int, line.split()[1:])
    if index != i or code != case.code or recovered != 16:
        raise ValueError(f'{case.name} wrong outcome: {line}')
    if sticky != (24 if code else 0) or held != (24 if case.mode == 13 else 0):
        raise ValueError(f'{case.name} hold coverage: {line}')
    if case.mode <= 5 and accepted != case.beat+1:
        raise ValueError(f'{case.name} did not stop on malformed beat: {line}')
    if case.beat >= 4080 and wr_row != 15:
        raise ValueError(f'{case.name} expected 15 buffered rows: {line}')
    if case.mode in (6, 7) and case.beat >= 4080 and (accepted, drain) != (4096, 8):
        raise ValueError(f'{case.name} missed final arithmetic error: {line}')
    if case.mode in (8, 9, 10) and (wr_row, drain) != {8: (15, 0), 9: (14, 8), 10: (15, 16)}[case.mode]:
        raise ValueError(f'{case.name} unexpected internal fault timing: {line}')

    source = 'external' if case.mode < 8 else 'force_row_valid' if case.mode <= 10 else 'reset'
    event = dict(name=case.name, source=source, fault=FAULTS[code],
                 inputs_accepted=accepted, write_index=wr_row)
    if case.mode < 10:
        event['injection_beat'] = case.beat
    if case.mode in (4, 5):
        event['scale_bits'] = f'0x{case.bits:04x}' if case.mode == 4 else f'0x{case.bits:08x}'
    if drain:
        event['drain_cycles'] = drain
    if held:
        event['blocked_send_cycles'] = held
    return event


def run():
    tests = list(cases())
    stimulus = ''.join(c.record() for c in tests).encode('ascii')
    ivl = os.environ.get('IVL_DIR')
    compiler = ['iverilog'] + (['-B', ivl] if ivl else [])
    runtime = ['vvp'] + (['-M', ivl] if ivl else [])
    with tempfile.TemporaryDirectory(prefix='ick-fault-') as scratch:
        (Path(scratch) / 'faults.txt').write_bytes(stimulus)
        subprocess.run(compiler + ['-g2012', '-Wall', '-s', 'projection_fault_tb', '-o', 'sim', *FILES],
                       check=True, cwd=scratch, timeout=60)
        sim = subprocess.run(runtime + ['sim'], cwd=scratch, text=True, stdout=subprocess.PIPE, timeout=180)
        lines = sim.stdout.splitlines()
        records = [s for s in lines if s.startswith('CASE ')]
        if sim.returncode or len(records) != len(tests) or f'PASS {len(tests)}' not in lines:
            raise RuntimeError(sim.stdout)
    events = [verify(test, i, records[i]) for i, test in enumerate(tests)]
    version = subprocess.check_output(compiler + ['-V'], text=True, stderr=subprocess.STDOUT)
    return dict(simulator=version.splitlines()[0], cases=len(tests),
                sources=Counter(event['source'] for event in events),
                fault_codes=dict(enumerate(FAULTS)), outcomes=Counter(event['fault'] for event in events),
                sticky_cycles_per_fault=24, post_reset_idle_cycles=20,
                rejected_tile_publications=0, recovery_tiles=len(events),
                recovery_rows=len(events)*16, recovery_fp32_comparisons=len(events)*64,
                stimulus_sha256=hashlib.sha256(stimulus).hexdigest(),
                source_sha256={str(p.relative_to(ROOT)): hashlib.sha256(p.read_bytes()).hexdigest()
                               for p in [*FILES, Path(__file__).resolve()]},
                events=events)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, default=ROOT / 'results/projection_faults.json')
    args = parser.parse_args()
    eda = Path(os.environ.get('EDA_ROOT', ROOT / 'build/eda/usr')).resolve()
    if not shutil.which('iverilog') and (eda / 'bin/iverilog').exists():
        os.environ['PATH'] = str(eda / 'bin') + os.pathsep + os.environ['PATH']
        os.environ.setdefault('IVL_DIR', str(eda / 'lib/x86_64-linux-gnu/ivl'))
    report = run()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2) + '\n')
    print(json.dumps({k: v for k, v in report.items() if k not in ('events', 'source_sha256')}, indent=2))
