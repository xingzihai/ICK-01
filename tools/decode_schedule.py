"""Finite transfer and execution schedule for one four-request Qwen3-8B decode step."""
from collections import Counter
from dataclasses import asdict, dataclass, replace
from functools import lru_cache
import json

from .array_schedule import (A_BYTES, A_CYC, Array, EXEC, HZ, LANES, MODEL, ROOT, ROWS,
                             W_BYTES, W_CYC, divup, duration, evaluate, phases, positive)


BASE = Array(clusters=64, columns=1)
TOKENS, HISTORY, TARGET_MS = 4, 4096, 40
PACKET = LANES*4
MERGE_LANES, MERGE_DRAIN = 8, 4
W_LINE, A_LINE = 64, 16
W_GROUPS, A_GROUPS = W_CYC//8, A_CYC//8
PREFIX = TOKENS*(MODEL.hidden//128)*98
KV_WRITE = TOKENS*2*MODEL.n_kv*(MODEL.head+2)
KV_READ = KV_WRITE*HISTORY


@dataclass(frozen=True)
class Fabric:
    cross_phase: bool = True
    ext_Bps: int = BASE.ext_Bps
    act_Bps: int = BASE.act_Bps
    w_ports: int = 64
    a_ports: int = 4
    out_ports: int = 16
    buffered: bool = True

    def __post_init__(self):
        positive(self.ext_Bps, self.act_Bps, self.w_ports, self.a_ports, self.out_ports)
        if self.ext_Bps > 12*W_LINE*HZ or not PACKET*HZ <= self.act_Bps <= 33*A_LINE*HZ:
            raise ValueError('rate exceeds line capacity or cannot accept one output packet')
        if self.w_ports > BASE.clusters or self.a_ports > 8 or self.out_ports > BASE.clusters:
            raise ValueError('port count exceeds the number of endpoints')


@dataclass(frozen=True)
class Transfer:
    streams: int
    groups: int
    stripe_B: int
    line_B: int
    ingress_end: int
    send_cycles_per_group: int
    ready: int


def stripes(streams, groups, record, line, ports, rate):
    """Yield (first ingress cycle, ingress end, egress end), half-open.

    Packed stripes occupy whole lines. A line arrives when its last byte
    has earned service. No unused budget is carried to another transfer.
    Three independent pages allow a boundary cycle to write two pages
    while the third is being unpacked into eight ordered beats per stream.
    """
    size = divup(streams*record, line)*line
    send = divup(8*streams, min(ports, streams))
    fill = duration(size, rate)
    for i in range(groups):
        if fill <= send:
            # Do not run ahead when the issue ports are slower than ingress.
            start = i*send
            arrival = start+fill
        else:
            start = duration(i*size+line, rate)-1
            arrival = duration((i+1)*size, rate)
        yield start, arrival, arrival+send


@lru_cache(maxsize=64)
def transfer(streams, groups, record, line, ports, rate):
    size = divup(streams*record, line)*line
    pages = [0]*3
    last = 0
    for i, (start, arrival, finish) in enumerate(stripes(streams, groups, record, line, ports, rate)):
        if start < pages[i%3] or arrival < last:
            raise RuntimeError('DMA page collision or overlapping sends')
        pages[i%3] = last = finish
    return Transfer(streams, groups, size, line, arrival, finish-arrival, finish)


def weight(n, hw):
    return transfer(n, W_GROUPS, W_BYTES//W_GROUPS, W_LINE, hw.w_ports, hw.ext_Bps)


def activation(hw):
    return transfer(divup(BASE.clusters, BASE.fanout), A_GROUPS, A_BYTES//A_GROUPS,
                    A_LINE, hw.a_ports, hw.act_Bps)


def rounds():
    """One window fits four tokens. The vocabulary head ends with a short round."""
    body, head = phases(TOKENS, True)
    for layer in range(MODEL.layers+1):
        work = enumerate(body) if layer < MODEL.layers else [(len(body), head)]
        for index, phase in work:
            for first in range(0, phase.tiles, BASE.clusters):
                yield layer, index, first, min(BASE.clusters, phase.tiles-first)


def simulate(hw=Fabric(), trace=None):
    """A single external link and a separate local link, with explicit barriers.

    One phase is QKV, O, gate+up, each of the three down slices, or the head.
    A new phase waits for the preceding outputs and any KV/merge service.
    Only weights can be prefetched across that dependency.
    """
    a = activation(hw)
    lookup = duration(PREFIX, hw.ext_Bps)
    kv = duration(KV_WRITE, hw.ext_Bps) + duration(KV_READ, hw.ext_Bps)
    add_lanes = min(MERGE_LANES, hw.act_Bps//(12*HZ))
    merge = divup(TOKENS*MODEL.hidden, add_lanes)+MERGE_DRAIN
    out_ports = min(hw.out_ports, hw.act_Bps//(PACKET*HZ))
    costs = Counter(lookup=lookup)
    count = Counter()
    end, prev_issue, last_phase = lookup, None, None
    for ordinal, (layer, phase, first, n) in enumerate(rounds()):
        boundary = first == 0
        w = weight(n, hw)
        early = prev_issue is not None and (not boundary or hw.cross_phase)
        w_start = prev_issue+1 if early else None
        # Finish QKV, then serialize one KV write and one history read.
        # If O is already in flight, reserve the link until its fill retires.
        kv_cycles = kv if boundary and phase == 1 else 0
        merge_cycles = merge if boundary and last_phase in (4, 5) else 0
        dependency = end
        if kv_cycles and early:
            dependency = max(end, w_start+w.ready)
        a_start = dependency+kv_cycles+merge_cycles
        if not early:
            w_start = a_start
        a_cycles = a.ready if boundary else 0
        issue = max(a_start+a_cycles, w_start+w.ready)

        # Each cluster presents one 32-byte row per cycle for sixteen cycles.
        # With collectors, finish a serial drain before the next command.
        # Without them, groups of clusters must wait for output grants.
        drain = ROWS*divup(n, out_ports)
        stall = 0 if hw.buffered else drain-ROWS
        collect = drain if hw.buffered else 0
        retire = issue+1+EXEC+stall
        next_end = retire+collect
        if trace is not None:
            trace(dict(layer=layer, phase=phase, first_tile=first, clusters=n, slot=ordinal%2,
                       weight=[w_start, w_start+w.ready], issue=issue, retire=retire, end=next_end,
                       activation=[a_start, a_start+a_cycles] if boundary else None,
                       kv=[dependency, dependency+kv_cycles] if kv_cycles else None,
                       merge=[dependency, dependency+merge_cycles] if merge_cycles else None))
        exposed = issue-end-a_cycles-kv_cycles-merge_cycles
        if exposed < 0:
            raise RuntimeError('noncausal issue')
        costs.update(kv=kv_cycles, merge=merge_cycles, activation=a_cycles, exposed_weight=exposed,
                     execute=1+EXEC, output_stalls=stall, output_drain=collect)
        count.update(rounds=1, commands=n, phases=int(boundary), prefetch_boundaries=int(early and boundary),
                     weight_payload_B=n*W_BYTES, weight_link_B=w.groups*w.stripe_B,
                     activation_source_B=a.groups*a.stripe_B if boundary else 0,
                     activation_fill_B=BASE.clusters*A_BYTES if boundary else 0,
                     output_packets=n*ROWS, merge_sweeps=int(bool(merge_cycles)),
                     kv_services=int(bool(kv_cycles)))
        end, prev_issue, last_phase = next_end, issue, phase
    if sum(costs.values()) != end:
        raise RuntimeError('cycle conservation')
    count.update(external_B=count['weight_link_B']+PREFIX+MODEL.layers*(KV_WRITE+KV_READ),
                 output_B=PACKET*count['output_packets'],
                 merge_B=count['merge_sweeps']*TOKENS*MODEL.hidden*12)
    budget = TARGET_MS*HZ//1000
    return dict(fabric=asdict(hw), cycles=end, modeled_ms=1000*end/HZ,
                margin_ms=1000*(budget-end)/HZ, cycle_breakdown=dict(costs), counts=dict(count),
                full_weight=asdict(weight(BASE.clusters, hw)), activation=asdict(a),
                output_staging_B=BASE.clusters*ROWS*PACKET if hw.buffered else 0)


def report():
    reference = evaluate(BASE, TOKENS, True, HISTORY, True)
    hw = Fabric()
    cold = simulate(replace(hw, cross_phase=False))
    cross = simulate(hw)
    c = cross['counts']
    if (c['commands'] != reference['totals']['tasks'] or
        c['weight_payload_B'] != reference['weight_source_B'] or
        c['activation_source_B'] != reference['activation_source_B'] or
        c['output_B'] != reference['local']['fp32_emitted_including_padding_B'] or
        c['merge_B']//12 != reference['local']['ordered_down_fp32_adds']):
        raise RuntimeError('reference work changed')
    variants = {
        'external_95pct': dict(ext_Bps=hw.ext_Bps*95//100),
        'external_90pct': dict(ext_Bps=hw.ext_Bps*9//10),
        'external_75pct': dict(ext_Bps=hw.ext_Bps*3//4),
        'activation_50pct': dict(act_Bps=hw.act_Bps//2),
        'weight_48_ports': dict(w_ports=48),
        'weight_32_ports': dict(w_ports=32),
        'activation_2_ports': dict(a_ports=2),
        'activation_1_port': dict(a_ports=1),
        'output_4_ports': dict(out_ports=4),
        'output_1_port': dict(out_ports=1),
        'direct_16_ports': dict(buffered=False),
        'direct_4_ports': dict(buffered=False, out_ports=4),
    }
    sensitivity = {}
    for name, args in variants.items():
        r = simulate(replace(hw, **args))
        sensitivity[name] = dict(changes=args, cycles=r['cycles'], modeled_ms=r['modeled_ms'],
                                 margin_ms=r['margin_ms'])
    ref_merge = next(row for row in reference['serial_merge_sensitivity'] if row['add_lanes']==MERGE_LANES)
    return dict(model='Qwen3-8B', hz=HZ, requests=TOKENS, history=HISTORY, target_ms=TARGET_MS,
                clusters=BASE.clusters, waves_per_command=1, fanout=BASE.fanout,
                reference=dict(cold_ms=reference['modeled_ms'],
                               cold_with_8_adders_ms=ref_merge['modeled_with_serial_merge_ms'],
                               external_B=reference['external_B']),
                cold=cold, cross_phase=cross, sensitivity=sensitivity,
                traffic=dict(lookup_B=PREFIX, kv_write_B_per_layer=KV_WRITE,
                             kv_read_B_per_layer=KV_READ, tail_padding_B=c['external_B']-reference['external_B']),
                peak_B_per_cycle=dict(external_bus=12*W_LINE, local_bus=33*A_LINE,
                                      weight_group_head=hw.w_ports*14, activation_group_head=hw.a_ports*160,
                                      output_capture=BASE.clusters*PACKET, output_drain=hw.out_ports*PACKET,
                                      merge=MERGE_LANES*12),
                assumptions=['striped W image with per-group line alignment, 3 independent pages per source',
                             'KV serialized after QKV, activation depends on all prior phase outputs',
                             'eight FP32 adds per cycle plus four drain cycles per merge',
                             'local result scratch, no off-chip spills, no retries'],
                buffers=dict(weight_pages_B=3*weight(BASE.clusters, hw).stripe_B,
                             activation_pages_B=3*activation(hw).stripe_B,
                             local_stores_B=reference['window_storage_B'],
                             output_collectors_B=cross['output_staging_B'],
                             gate_up_B=2*TOKENS*MODEL.ff*4,
                             merge_operands_B=2*TOKENS*MODEL.hidden*4,
                             logits_B=TOKENS*MODEL.vocab*4),
                excludes=['attention arithmetic, norms, nonlinear operators, sampling',
                          'packing, source latency, link contention beyond modeled traffic, routing and host'],
                final_weight=asdict(weight(MODEL.vocab//ROWS%BASE.clusters, hw)))


if __name__ == '__main__':
    result = report()
    target = ROOT / 'results/decode_schedule.json'
    target.write_text(json.dumps(result, indent=2, allow_nan=False)+'\n')
    print(target)
    for label in ('cold', 'cross_phase'):
        print(label, result[label]['modeled_ms'], 'ms')
