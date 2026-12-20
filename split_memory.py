#!/usr/bin/env python3
"""Separate programmable weight store. Qwen3-8B W4 or W6, B=4/T=4096.
This is a requirement on a future supplier, not a model of a known device.
"""
from math import floor, isfinite
import argparse
import json
from explore import MODELS, estimate, GB, GiB

m = MODELS['qwen8']
r = estimate()
w_bytes, kv_bytes = r['matrix_and_lookup_bytes'], r['kv_io_bytes']
kv_layer = kv_bytes//m.layers
kv_write = 4*r['kv_bytes_per_token']//m.layers
# Contiguous 128-token pages, all 8 heads, one layer of K and V.
page = 128*r['kv_bytes_per_token']//m.layers
qkv_bytes = (m.q_dim+2*m.n_kv*m.head)*m.hidden*66//128
layer_bytes = (m.body//m.layers)*66//128


def predict(weight_gbs, bus, stage_mib, wbits=4):
    # Total weight time + sum of uncovered attention intervals.
    # In layer 0, only QKV projection overlaps prefetch. Later layers can
    # use the preceding O/MLP and current QKV. FIFO read and write ports
    # assumed independent, 256GB/s read. No cross-layer lookahead beyond one.
    bw = bus*8.533/8*.70*GB
    wb = weight_gbs*GB
    stride = {4:66, 6:98}[wbits]
    ratio = stride/66
    passes = 2 if wbits==6 else 1
    lin_rate = 12*1024*1e9*.60 / 4 * (stride/128)/passes
    wb = min(wb,lin_rate)
    total = w_bytes*ratio/wb + .001
    hidden = 0
    for i in range(m.layers):
        window = (layer_bytes if i else qkv_bytes)*ratio/wb
        saved = floor(min(window*bw,stage_mib*(1<<20),kv_layer-kv_write)/page)*page
        hidden += saved
        # All KV flows through a dual-port FIFO. For zero prefetch the data can bypass.
        # Includes a separate write after the old K/V reads.
        att = 2*4*m.q_dim*4097/(12*1024*1e9*.60/2)
        total += max((kv_layer-kv_write-saved)/bw,(kv_layer-kv_write)/(256*GB),att)+kv_write/bw
    return total,hidden


def evaluate(bus=96,stage_mib=8,weight_gbs=200,target=25,mem_price=10,wbits=4):
    if (wbits not in (4,6) or bus not in (32,64,96,128) or not 0 <= stage_mib <= 64 or weight_gbs<=0 or
            not 0<target<1000 or mem_price<0 or
            not all(map(isfinite,[stage_mib,weight_gbs,target,mem_price]))):
        raise ValueError("invalid split memory point")
    latency, overlap = predict(weight_gbs,bus,stage_mib,wbits)
    reads = w_bytes//66*(wbits*16+2)
    # Round prefetch down to whole pages. At a page boundary slightly faster
    # transfers can lose a prefetched page, so scan integer GB/s values.
    def minimum(fifo):
        return next((i for i in range(1,1001) if predict(i,bus,fifo,wbits)[0]<=1/target),None)
    cap = bus//32*2
    need = r['kv_reserved_bytes']/GiB+.5
    return dict(wbits=wbits,kv_bus_bits=bus,kv_gib=cap,kv_fits=cap>=need,stage_mib=stage_mib,
                kv_bandwidth_gbs=bus*8.533/8*.70,
                target_per_user_tps=target, weight_only_lower_bound_gbs=reads/(1/target-.001)/GB,
                min_serial_weight_gbs=minimum(0),min_staged_weight_gbs=minimum(stage_mib),
                trial_weight_gbs=weight_gbs,trial_prefetched_MB=overlap/1e6,
                trial_per_user_tps=1/latency, trial_total_tps=4/latency,
                meets_target=latency<=1/target and cap>=need,
                net_extra_cost_cap_vs_192_usd=(12-cap)*mem_price,
                weight_read_w_per_pj_bit=8*reads/latency*1e-12)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--bus',type=int,choices=[32,64,96,128],default=96)
    parser.add_argument('--stage-mib',type=float,default=8)
    parser.add_argument('--weight-gbs',type=float,default=200)
    parser.add_argument('--target',type=float,default=25)
    parser.add_argument('--mem-price',type=float,default=10)
    parser.add_argument('--wbits',type=int,choices=[4,6],default=4)
    print(json.dumps(evaluate(**vars(parser.parse_args())),indent=2))
