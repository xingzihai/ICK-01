"""Deterministic offline projection ordering and finite shared-source scheduling."""
import argparse
from collections import Counter
from dataclasses import asdict, dataclass, replace
from functools import lru_cache
import json
from pathlib import Path

from explore import MODELS
from .pe_traffic import model_layout

ROOT=Path(__file__).resolve().parents[1]
HZ=250_000_000
W_BYTES,W_CYC=50176,4096
A_BYTES,A_CYC=33792,256
EXEC=4122
K,ROWS,LANES=4096,16,8
POLICIES=('weight','activation','paired')
MODEL=MODELS['qwen8']


def divup(x,y):
    return (x+y-1)//y


def positive(*xs):
    if any(type(x) is not int or x<1 for x in xs):
        raise ValueError('expected positive integer sizes')


@dataclass(frozen=True)
class Array:
    clusters:int=256
    columns:int=32         # cluster columns assigned distinct token windows
    waves:int=4            # maximum waves per window
    policy:str='activation'
    fanout:int=8           # applies separately along both axes
    ext_Bps:int=191_139_200_000
    act_Bps:int=132_000_000_000

    def __post_init__(self):
        positive(self.clusters,self.columns,self.waves,self.fanout,self.ext_Bps,self.act_Bps)
        if self.columns>self.clusters or self.waves>4 or self.policy not in POLICIES:
            raise ValueError('unsupported grouping')


@dataclass(frozen=True)
class Phase:
    # Only concatenate outputs sharing exactly the same input and K slice.
    tensors:tuple            # ordered (tensor name, count of output rows)
    tokens:int
    k:int=K
    part:int=0
    first:int=0

    def __post_init__(self):
        positive(self.tokens,self.k)
        if not self.tensors or self.part not in range(divup(self.k,K)) or self.first<0:
            raise ValueError('empty phase or invalid K slice/token origin')
        for name,n in self.tensors:
            positive(n)

    @property
    def tiles(self):
        return sum(divup(n,ROWS) for _,n in self.tensors)

    @property
    def valid_k(self):
        return min(K,self.k-self.part*K)

    def output(self,tile):
        if tile<0:
            raise IndexError(tile)
        for name,n in self.tensors:
            if tile<divup(n,ROWS):
                return name,tile*ROWS,min(ROWS,n-tile*ROWS)
            tile-=divup(n,ROWS)
        raise IndexError(tile)


@dataclass(frozen=True)
class Round:
    row:int                # first index in concatenated list of 16-row tiles
    nr:int
    window:int             # first token window
    nc:int
    stride:int             # preserve cluster IDs on a short trailing group


def order(phase,hw):
    """Compressed replayable order. No combinatorial search or random choices."""
    windows=divup(phase.tokens,LANES*hw.waves)
    stride=min(hw.columns,windows)
    height=hw.clusters//stride
    tiles=phase.tiles
    rows=range(0,tiles,height)
    cols=range(0,windows,stride)
    if hw.policy=='activation':
        # The last group may have fewer token windows. Repurpose unused
        # cluster columns as rows without disturbing any live A reuse.
        for c in cols:
            width=min(stride,windows-c)
            available=hw.clusters//width
            for r in range(0,tiles,available):
                yield Round(r,min(available,tiles-r),c,width,width)
        return
    elif hw.policy=='weight':
        sequence=((r,c) for r in rows for c in cols)
    else:
        # Work on pairs of row panels. Both tags can stay in the ping-pong
        # slots across windows. The last panel can consist of just one tile.
        sequence=((r,c) for j in range(0,len(rows),2)
                  for c in cols for r in rows[j:j+2])
    for r,c in sequence:
        yield Round(r,min(height,tiles-r),c,min(stride,windows-c),stride)


def tasks(phase,hw,rnd):
    """Expand one descriptor into (cluster,tile,window,first token,valid tokens)."""
    size=LANES*hw.waves
    for i in range(rnd.nr):
        for j in range(rnd.nc):
            w=rnd.window+j
            yield i*rnd.stride+j,rnd.row+i,w,phase.first+w*size,min(size,phase.tokens-w*size)


def duration(nbytes,rate):
    return divup(nbytes*HZ,rate)


def simulate(phase,hw,trace=None):
    """Schedule one cold phase, returning exact integer counters for this policy.

    Each global step has a barrier. One W transfer may run ahead into each
    spare slot after the previous command is accepted. A is single buffered.
    Source bandwidth is shared fluid service, with no cross-step burst credits.
    """
    active=[0]*hw.clusters
    tags=[[-1,-1] for _ in active]
    acts=[-1]*hw.clusters
    stats=Counter()
    end=next_prefetch=0
    for rnd in order(phase,hw):
        misses=[0]*rnd.nr
        reloads=[0]*rnd.nc
        length=[0]*rnd.nc
        n_waves=hits=swaps=0
        commands=[] if trace is not None else None
        for c,t,w,first,n in tasks(phase,hw,rnd):
            nw=divup(n,LANES)
            length[w-rnd.window]=nw
            n_waves+=nw
            slot=active[c]
            fill=False
            if tags[c][slot]==t:
                hits+=1
            else:
                slot^=1
                if tags[c][slot]!=t:
                    misses[t-rnd.row]+=1
                    tags[c][slot]=t
                    fill=True
                else:
                    swaps+=1
                active[c]=slot
            load=acts[c]!=w
            if load:
                reloads[w-rnd.window]+=1
                acts[c]=w
            if commands is not None:
                name,row,valid=phase.output(t)
                commands.append(dict(cluster=c,tensor=name,row=row,rows=valid,k=phase.part*K,
                                     valid_k=phase.valid_k,first_token=first,tokens=n,waves=nw,
                                     tile_id=t,window_id=w,
                                     slot=slot,load_weight=fill,load_activation=load))
        # Only identical objects can share a source transfer. All recipients
        # still incur a local write. A source beat has at most fanout sinks.
        wb=W_BYTES*sum(divup(m,hw.fanout) for m in misses)
        ab=A_BYTES*sum(divup(m,hw.fanout)*l for m,l in zip(reloads,length))
        wc=max(W_CYC if wb else 0,duration(wb,hw.ext_Bps))
        ac=max(max((l*A_CYC for m,l in zip(reloads,length) if m),default=0),
               duration(ab,hw.act_Bps))
        ready_a=end+ac
        ready_w=next_prefetch+wc
        issue=max(ready_a,ready_w)
        execute=1+EXEC*max(length)
        stats.update(rounds=1,tasks=rnd.nr*rnd.nc,waves=n_waves,
                     execute_cycles=execute,weight_dma_cycles=wc,
                     activation_dma_cycles=ac,weight_exposed_cycles=issue-ready_a,
                     weight_source_B=wb,activation_source_B=ab,
                     weight_fill_B=W_BYTES*sum(misses),
                     activation_fill_B=A_BYTES*sum(m*l for m,l in zip(reloads,length)),
                     active_hits=hits,other_slot_hits=swaps)
        if commands is not None:
            trace(dict(w_interval=[next_prefetch,ready_w] if wb else None,
                       a_interval=[end,ready_a] if ab else None,
                       weight_source_B=wb,activation_source_B=ab,issue=issue,
                       end=issue+execute,commands=commands))
        next_prefetch=issue+1
        end=issue+execute
    stats['cycles']=end
    stats['useful_MAC']=phase.tokens*phase.valid_k*sum(n for _,n in phase.tensors)
    stats['useful_output_B']=4*phase.tokens*sum(n for _,n in phase.tensors)
    stats['distinct_weight_B']=phase.tiles*W_BYTES
    if stats['cycles']!=stats['execute_cycles']+stats['activation_dma_cycles']+stats['weight_exposed_cycles']:
        raise RuntimeError('overlap accounting')
    if (stats['waves']!=phase.tiles*divup(phase.tokens,LANES) or
        stats['tasks']!=stats['weight_fill_B']//W_BYTES+stats['active_hits']+stats['other_slot_hits']):
        raise RuntimeError('coverage accounting')
    return dict(stats)


@lru_cache(maxsize=256)
def cached(phase,hw):
    return simulate(phase,hw)


def phases(tokens,decode):
    """Only the last prompt token needs vocabulary logits. Decode uses all."""
    positive(tokens)
    m=MODEL
    kv=m.n_kv*m.head
    body=[Phase((('q',m.q_dim),('k',kv),('v',kv)),tokens),
          Phase((('o',m.hidden),),tokens),
          Phase((('gate',m.ff),('up',m.ff)),tokens)]
    body.extend(Phase((('down',m.hidden),),tokens,m.ff,i) for i in range(divup(m.ff,K)))
    return body,Phase((('lm_head',m.vocab),),tokens if decode else 1,
                      first=0 if decode else tokens-1)


def evaluate(hw,tokens=1024,decode=False,context=0,detail=False):
    if type(context) is not int or context<0 or (not decode and context):
        raise ValueError('fresh prompt or nonnegative history required')
    m=MODEL
    body,head=phases(tokens,decode)
    stats=Counter()
    stages=[]
    for phase in [*body,head]:
        count=1 if phase==head else m.layers
        data=cached(phase,hw)
        for k,v in data.items(): stats[k]+=v*count
        if detail:
            stages.append(dict(phase=asdict(phase),repeats=count,per_phase=data))
    # Single shared external link. Do not sum W transfer time again: the
    # solver has already charged cold fills and every exposed prefetch stall.
    kv_layer=2*m.n_kv*(m.head+2)      # KV8 plus FP16 scale per head
    lookup=tokens*(m.hidden//128)*98
    kv_write=tokens*kv_layer*m.layers
    kv_read=kv_write*context
    io_cycles=duration(lookup,hw.ext_Bps)+m.layers*duration((kv_read+kv_write)//m.layers,hw.ext_Bps)
    ext=stats['weight_source_B']+lookup+kv_write+kv_read
    cycles=stats['cycles']
    scheduled_mac=stats['waves']*LANES*ROWS*K
    seconds=cycles/HZ
    result=dict(array=asdict(hw),tokens=tokens,history=context,
                workload='decode' if decode else 'prefill',
                window_storage_B=hw.clusters*(2*W_BYTES+4*A_BYTES),
                projection_ms=round(1000*seconds,6),
                external_KV_lookup_ms=round(1000*io_cycles/HZ,6),
                modeled_ms=round(1000*(cycles+io_cycles)/HZ,6),
                activation_source_GBs=round(stats['activation_source_B']/seconds/1e9,6),
                activation_source_B=stats['activation_source_B'],
                weight_source_B=stats['weight_source_B'],external_B=ext,
                weight_scan_factor=round(stats['weight_source_B']/stats['distinct_weight_B'],6),
                useful_slot_fraction=round(stats['useful_MAC']/scheduled_mac,6),
                cluster_wave_fraction=round(stats['waves']*EXEC/(hw.clusters*cycles),6),
                useful_fraction=round(stats['useful_MAC']*EXEC/(hw.clusters*cycles*LANES*ROWS*K),6),
                execution_ms=round(1000*stats['execute_cycles']/HZ,6),
                activation_dma_ms=round(1000*stats['activation_dma_cycles']/HZ,6),
                exposed_weight_ms=round(1000*stats['weight_exposed_cycles']/HZ,6))
    if detail:
        adds=tokens*m.hidden*m.layers*(divup(m.ff,K)-1)
        # Optional post-pass: two FP32 operands and one result, all on chip.
        # Store both operands before a sweep, so no add overlaps projection.
        post=[]
        count=tokens*m.hidden
        for lanes in (1,8,32):
            sweep=max(divup(count,lanes),duration(count*12,hw.act_Bps))
            extra=sweep*m.layers*(divup(m.ff,K)-1)
            post.append(dict(add_lanes=lanes,extra_cycles=extra,
                             modeled_with_serial_merge_ms=1000*(cycles+io_cycles+extra)/HZ))
        result.update(totals=dict(stats),phases=stages,
                      serial_merge_sensitivity=post,
                      external=dict(lookup_B=lookup,kv_read_B=kv_read,kv_write_B=kv_write,
                                    serialized_cycles=io_cycles,link_only_floor_ms=1000*ext/hw.ext_Bps),
                      local=dict(weight_to_broadcast_B=stats['waves']*W_BYTES,
                                 activation_row_payload_B=stats['waves']*ROWS*A_BYTES,
                                 fp32_emitted_including_padding_B=stats['waves']*ROWS*LANES*4,
                                 simultaneous_output_peak_B_per_cycle=hw.clusters*LANES*4,
                                 final_useful_fp32_B=stats['useful_output_B']-adds*4,
                                 ordered_down_fp32_adds=adds,
                                 down_partial_spill_read_plus_write_B=adds*8,
                                 down_running_sum_buffer_B=tokens*m.hidden*4,
                                 kv_layer_prefill_live_B=0 if decode else tokens*kv_layer))
    return result


def trace_file(path,hw,tokens,decode):
    """Lossless per-cluster commands. Identical layers replay the same template."""
    body,head=phases(tokens,decode)
    if divup(tokens,hw.waves*LANES)>65536:
        raise ValueError('window identifier exceeds 16 bits')
    path.parent.mkdir(parents=True,exist_ok=True)
    with path.open('w') as f:
        def emit(record):
            f.write(json.dumps(record,separators=(',',':'))+'\n')
        emit(dict(array=asdict(hw),body_repeats=MODEL.layers,body_phases=len(body),
                  tokens=tokens,decode=decode,cycles='phase-local, half-open intervals',
                  epoch='zero-based layer index, head uses body_repeats',
                  tile_and_window='upper 16 bits phase+1, lower 16 bits tile_id or window_id'))
        for index,p in enumerate([*body,head]):
            emit(dict(phase=index,layout=asdict(p)))
            simulate(p,hw,emit)


def report():
    layout=model_layout()
    base=Array()
    tests=[]
    for n in (64,128,192,256):
        for columns in (1,2,4,8,16,32):
            for policy in POLICIES:
                tests.append(evaluate(replace(base,clusters=n,columns=columns,policy=policy)))
    choices={}
    for n in (64,128,192,256):
        candidates=[r for r in tests if r['array']['clusters']==n]
        best=min(candidates,key=lambda r:(r['modeled_ms'],r['external_B'],r['activation_source_B'],
                                          r['array']['policy']!='activation'))
        choices[str(n)]=best['array']
    winner=Array(**choices['256'])
    prompt=evaluate(winner,detail=True)
    decode=evaluate(winner,4,True,4096,True)
    if (decode['totals']['distinct_weight_B']!=layout['scan_B'] or
        decode['weight_source_B']!=layout['scan_B']):
        raise RuntimeError('inconsistent Qwen3-8B layout')
    sensitivity={}
    for key,hw in [('unicast',replace(winner,fanout=1)),
                   ('fanout_4',replace(winner,fanout=4)),
                   ('ext_75pct',replace(winner,ext_Bps=winner.ext_Bps*3//4)),
                   ('ext_50pct',replace(winner,ext_Bps=winner.ext_Bps//2)),
                   ('act_50pct',replace(winner,act_Bps=winner.act_Bps//2)),
                   ('act_25pct',replace(winner,act_Bps=winner.act_Bps//4)),
                   ('half_window',replace(winner,waves=2)),
                   ('one_wave',replace(winner,waves=1))]:
        sensitivity[key]=[evaluate(hw),evaluate(hw,4,True,4096)]
    return dict(model='Qwen3-8B',hz=HZ,hardware=dict(weight_B=W_BYTES,weight_cycles=W_CYC,
                activation_B=A_BYTES,activation_cycles=A_CYC,exec_per_wave=EXEC,
                command_cycles=1,lanes=LANES,rows=ROWS,k=K,projection_units_per_cluster=2),
                assumptions=['cold phase barriers, synchronous rounds, ideal rate sharing',
                             'independent activation source, no spill to shared external memory',
                             'no external attention history reads during fresh prefill',
                             'W uses the shared external link, KV and lookup serialized'],
                excludes=['attention arithmetic, normalization, nonlinear operators and sampling',
                          'output stalls, K merge latency, routing, bank conflicts, host overhead'],
                selected_by_cluster_count=choices,prefill=prompt,decode=decode,
                decode_comparison=[evaluate(Array(**a),4,True,ctx) for a in choices.values()
                                   for ctx in (1024,4096)],
                sensitivity=sensitivity,
                tail_and_low_fill=[evaluate(winner,t) for t in (1,4,9,32,33,1025)],
                sweep=tests)


if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--trace',type=Path,help='emit layer and head command templates as JSONL')
    ap.add_argument('--decode',action='store_true',help='trace a decode step')
    ap.add_argument('--tokens',type=int,help='prompt positions or decode requests in trace')
    ap.add_argument('--clusters',type=int,default=256)
    ap.add_argument('--columns',type=int,default=32)
    ap.add_argument('--policy',choices=POLICIES,default='activation')
    ap.add_argument('--waves',type=int,default=4)
    ap.add_argument('--fanout',type=int,default=8)
    args=ap.parse_args()
    if args.trace:
        hw=Array(args.clusters,args.columns,args.waves,args.policy,args.fanout)
        n=args.tokens if args.tokens is not None else (4 if args.decode else 1024)
        trace_file(args.trace,hw,n,args.decode)
        print(args.trace)
    else:
        out=report()
        dest=ROOT/'results/array_schedule.json'
        dest.write_text(json.dumps(out,indent=2,allow_nan=False)+'\n')
        print(dest,out['selected_by_cluster_count'])
        print(out['prefill']['modeled_ms'],out['decode']['modeled_ms'])
