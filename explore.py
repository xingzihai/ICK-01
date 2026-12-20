#!/usr/bin/env python3
"""Inference design exploration. Decimal bandwidth, binary capacity. No dependencies."""
import argparse
import csv
from dataclasses import asdict, dataclass
import json
from math import ceil, isfinite
from pathlib import Path

GiB = 1 << 30
GB = 10**9


@dataclass(frozen=True)
class Model:
    layers: int
    hidden: int
    ff: int
    n_q: int
    n_kv: int
    head: int
    vocab: int
    tied: bool
    qk_norm: bool

    @property
    def body(self):
        h = self.hidden
        return self.layers * (2*h*(self.n_q+self.n_kv)*self.head + 3*h*self.ff)

    @property
    def embed(self):
        return self.vocab * self.hidden

    @property
    def norm_bytes(self):
        return 2*((2*self.layers+1)*self.hidden + 2*self.head*self.layers*self.qk_norm)

    @property
    def params(self):
        return self.body + (2-self.tied)*self.embed + self.norm_bytes//2

    @property
    def q_dim(self):
        return self.n_q * self.head


MODELS = {
    'qwen8': Model(36, 4096, 12288, 32, 8, 128, 151936, False, True),
    'llama8': Model(32, 4096, 14336, 32, 8, 128, 128256, False, False),
    'qwen06': Model(28, 1024, 3072, 16, 8, 128, 151936, True, True),
}


@dataclass(frozen=True)
class Case:
    model: str = 'qwen8'
    batch: int = 4
    context: int = 4096       # history before current token
    shared: int = 0           # identical, aligned prefix, read once
    wbits: int = 4
    kvbits: int = 8
    bus: int = 192
    efficiency: float = 0.70
    step_ms: float = 1.0
    images: int = 1           # resident weights, one active KV pool
    target: float = 25.0
    # Illustrative board energy budget, not device measurements
    fixed_w: float = 11.0
    pj_bit: float = 6.0
    pj_mac: float = 1.0       # per 4x8 equivalent
    reload_gbs: float = 12.0

    def check(self):
        if not all(isfinite(v) for v in asdict(self).values() if isinstance(v, float)):
            raise ValueError("nonfinite case input")
        if self.model not in MODELS or self.bus not in (128,192,256):
            raise ValueError("unsupported model or interface")
        if self.wbits not in (3,4,6,8) or self.kvbits not in (4,8,16):
            raise ValueError("unsupported precision")
        if not (1 <= self.batch <= 4 and 0 <= self.shared <= self.context <= 32768
                and self.shared % 128 == 0 and self.images in (1,2)):
            raise ValueError("invalid batch, context, prefix alignment or image count")
        if not (0 < self.efficiency <= 1 and self.target > 0 and 0 <= self.step_ms < 1000/self.target
                and min(self.fixed_w,self.pj_bit,self.pj_mac) >= 0 and self.reload_gbs > 0):
            raise ValueError("invalid bandwidth, power, latency or target")


def estimate(c=Case()):
    c.check()
    m = MODELS[c.model]
    b, t, p = c.batch, c.context, c.shared
    # All these shapes have K divisible by 128. Each 128 weights has one FP16 scale.
    wp = (c.wbits + 16/128)/8
    k = 2*m.layers*m.n_kv*(m.head*c.kvbits//8 + (2 if c.kvbits < 16 else 0))
    image = int((m.body+(2-m.tied)*m.embed)*wp) + m.norm_bytes
    linear = int((m.body+m.embed+b*m.hidden)*wp)  # norms pinned in SRAM
    kv = (p+b*(t-p+1))*k                      # past read and current write
    kv_capacity = (p+b*ceil((t-p+1)/128)*128)*k
    needed = c.images*image + kv_capacity + GiB//2
    capacity = c.bus//32 * 2*GiB
    peak = c.bus*8.533/8                       # GB/s
    bw = peak*c.efficiency*GB
    # Serial phases. Overlap each phase's arithmetic and its corresponding reads.
    lin_mac = b*(m.body+m.embed)
    att_mac = 2*b*m.layers*m.q_dim*(t+1)
    peak_mac = 12*1024*1e9                     # fixed 12 tiles even in bus sensitivity
    # Signed W6 and W8 require two passes through the W4 multiplier.
    # Both planes are derived on chip, so off-chip bandwidth is charged once.
    passes = 2 if c.wbits > 4 else 1
    lin_time = lin_mac*passes/(peak_mac*.60)
    att_time = att_mac*(4 if c.kvbits==16 else 2)/(peak_mac*.60)
    overhead = c.step_ms/1000
    seconds = overhead + max(linear/bw,lin_time) + max(kv/bw,att_time)
    transfers = linear+kv
    slack = 1/c.target-overhead
    # Solve max(W/B,L)+max(K/B,A)<=slack, including either compute-bound phase.
    if lin_time + att_time > slack:
        required = None
    else:
        required = max(transfers/slack, linear/(slack-att_time), kv/(slack-lin_time))/GB
    mac4 = lin_mac*passes+att_mac*(4 if c.kvbits==16 else 2)
    energy = c.fixed_w*seconds + (transfers*8*c.pj_bit + mac4*c.pj_mac)*1e-12
    # One fresh 1024-token prompt, no batching. Arithmetic-only at 60% utilization.
    n = 1024
    prompt_mac = (m.body*n+m.embed)*passes
    prompt_mac += m.layers*m.q_dim*n*(n+1)*(4 if c.kvbits==16 else 2)
    prompt_s = prompt_mac/(peak_mac*.60)
    return dict(params=m.params, image_bytes=image, kv_bytes_per_token=k,
                matrix_and_lookup_bytes=linear, kv_io_bytes=kv, step_bytes=transfers,
                kv_reserved_bytes=kv_capacity, needed_gib=needed/GiB, capacity_gib=capacity/GiB,
                fits=needed<=capacity, peak_gbs=peak, effective_gbs=bw/GB,
                min_gbs=required, min_efficiency=None if required is None else required/peak,
                step_ms_est=seconds*1000, per_user_tps=1/seconds, total_tps=b/seconds,
                meets_mean_target=needed<=capacity and seconds<=1/c.target,
                prompt_1k_compute_ms=prompt_s*1000, reload_transfer_ms=image/c.reload_gbs/1e6,
                sram_mm2_at_38_1_mbit=image*8/38.1e6,
                active_w=energy/seconds, active_j_per_token=energy/b)


@dataclass(frozen=True)
class Costs:
    # Scenario assumptions in USD, not quotes or observed GPU results.
    gpu_price: float = 1000
    gpu_tps: float = 200
    gpu_w: float = 55
    gpu_idle: float = 15
    asic_idle: float = 6
    board_ex_mem: float = 130
    mem_per_gib: float = 10
    nre_m: float = 30
    units: int = 100000
    years: float = 3
    duty: float = .5
    demand: float = 0.0    # optional average tokens/s per card, burst to full throughput
    usd_kwh: float = .12
    pue: float = 1.2
    saving: float = .2

    def check(self):
        if not all(isfinite(v) and v >= 0 for v in asdict(self).values()):
            raise ValueError('cost inputs must be finite and nonnegative')
        if (not 0 < self.duty <= 1 or self.pue < 1 or not 0 <= self.saving < 1
                or min(self.gpu_tps,self.gpu_w,self.gpu_price,self.units,self.years) <= 0):
            raise ValueError("invalid economic assumptions")


def compare(r, a=Costs()):
    a.check()
    if not r['fits']:
        return {'status':'capacity exceeded, no economic result'}
    hours = a.years*365*24
    x, g = r['total_tps'], a.gpu_tps
    if a.demand > min(x,g):
        return {'status':'single board cannot sustain specified demand'}
    xd, gd = (a.demand/x,a.demand/g) if a.demand else (a.duty,a.duty)
    def elec(w,idle,duty):
        return hours*(w*duty+idle*(1-duty))*a.pue*a.usd_kwh/1000
    xe, ge = elec(r['active_w'],a.asic_idle,xd), elec(a.gpu_w,a.gpu_idle,gd)
    xm, gm = [hours*3600*d*rate/1e6 for d,rate in [(xd,x),(gd,g)]]
    variable = a.board_ex_mem + a.mem_per_gib*r['capacity_gib']
    cap = variable+a.nre_m*1e6/a.units
    xt, gt = (cap+xe)/xm, (a.gpu_price+ge)/gm
    def volume(factor):
        gap = factor*(a.gpu_price+ge)*xm/gm-xe-variable
        if gap < 0 or (gap == 0 and a.nre_m > 0):
            return None
        return max(1,ceil(a.nre_m*1e6/gap)) if gap else 1
    fraction = 1-a.saving
    return dict(asic_duty=xd, gpu_duty=gd, variable_usd=variable, amortized_board_usd=cap,
                gpu_active_j_per_token=a.gpu_w/g,
                asic_limit_w_for_saving=fraction*x*a.gpu_w/g,
                energy_saving=1-r['active_j_per_token']/(a.gpu_w/g),
                gpu_usd_per_M=gt, asic_usd_per_M=xt, cost_saving=1-xt/gt,
                max_board_usd_for_saving=fraction*(a.gpu_price+ge)*xm/gm-xe,
                tco_parity_units=volume(1), tco_saving_units=volume(fraction),
                meets_scenario=(r['meets_mean_target'] and xt<=gt*fraction and
                                r['active_j_per_token']<=a.gpu_w/g*fraction))


def sweep(path):
    rows = []
    for model in MODELS:
        for bus in [128,192,256]:
            for batch in [1,4]:
                for context in [1024,4096,8192,16384]:
                    for shared in ([0,context*3//4] if batch>1 else [0]):
                        for bits in [4,8,16]:
                            c = Case(model=model,bus=bus,batch=batch,context=context,
                                     shared=shared,kvbits=bits)
                            rows.append({**asdict(c),**estimate(c)})
    with Path(path).open('w',encoding='utf-8',newline='') as out:
        writer = csv.DictWriter(out,fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for group in (Case,Costs):
        section = parser.add_argument_group(group.__name__)
        for key,default in asdict(group()).items():
            section.add_argument('--'+key.replace('_','-'),type=type(default),default=default)
    parser.add_argument('--sweep',metavar='CSV',help='write fixed sensitivity grid')
    args = parser.parse_args()
    if args.sweep:
        sweep(args.sweep)
    try:
        c,a = [group(**{k:getattr(args,k) for k in asdict(group())}) for group in (Case,Costs)]
        r = estimate(c)
        print(json.dumps(dict(case=asdict(c), estimate=r, assumptions=asdict(a),
                              comparison=compare(r,a)),indent=2,allow_nan=False))
    except ValueError as e:
        parser.error(str(e))
