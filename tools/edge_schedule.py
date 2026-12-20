"""Plan same-side issue without moving W and replay one-wave A storage with finite ports."""
import json
from pathlib import Path
from .edge_common import OUT,digest
from .shared_common import write
from .array_schedule import HZ,A_BYTES,divup
from .array_multicast import prefill
from .shared_schedule import replay

EXEC=4123


def assign_resident(choices):
    """One 8-lane group. Each bit denotes an interchangeable, already valid W replica.

    Keep input task order. Minimize enabled wings, then prefer the physically
    shorter low wing. If there is no legal matching, return None to defer.
    """
    if not 1<=len(choices)<=8 or any(type(x)!=int or not 0<x<256 for x in choices):
        raise ValueError('one nonempty lane mask per task required')
    state={0:()}
    for allowed in choices:
        nxt={}
        for used,lanes in state.items():
            for c in range(8):
                bit=1<<c
                if bit&allowed and not used&bit:
                    nxt.setdefault(used|bit,lanes+(c,))
        state=nxt
    if not state:
        return None
    cost=lambda m:(int(bool(m&15))+int(bool(m&240)),bool(m&240),m)
    mask=min(state,key=cost)
    return dict(mask=mask,lanes=list(state[mask]))


def phase(p,policy='reverse',ports=4,stall=0):
    """Replay issue/completion in half-open cycles. No overlap within an A bank.

    A and W sources and the output DMA are independent. A transfers are
    scheduled in column batches; outputs share 256 B/clock, draining complete
    groups one at a time. W uses a global two-slot barrier before replacement.
    """
    if policy not in ('linear','reverse','barrier') or type(ports)!=int or ports not in (1,2,4) or type(stall)!=int or stall<0:
        raise ValueError('invalid policy or service')
    if any(type(p.get(k))!=int or p[k]<=0 for k in ('rounds','w_dma_per_round')):
        raise ValueError('positive integer rounds and W service time required')
    head=p['op']=='lm_head'
    groups=1 if head else 32
    waves=1 if head else 4
    batches=divup(groups,ports)
    size=min(ports,groups)
    # 1,056 B per stream every eight clocks. Charge eight startup clocks
    # for each batch, even for a partial batch. Do not pipeline batch switches.
    a_time=256+8
    w_time=p['w_dma_per_round']
    write_time=divup(size*8*512,256)
    free=[0]*batches
    tag=[None]*batches
    drained=[0]*batches
    released=[0,0]
    a_end=w_end=sink=loads=commands=hits=0
    for r in range(p['rounds']):
        slot=r%2
        w_end=max(w_end,released[slot])+w_time
        seq=list(range(waves))
        if policy!='linear' and r%2:
            seq.reverse()
        for w in seq:
            # Fill the next wave immediately upon local completion. Lane
            # groups carry their own issue timestamp. All must use a unique tag.
            for b in range(batches):
                if tag[b]!=w:
                    a_end=max(a_end,free[b])+a_time
                    free[b]=a_end
                    tag[b]=w
                    loads+=size
                else:
                    hits+=size
            if policy=='barrier':
                free=[max(free)]*batches
            for b in range(batches):
                # One provisional 4 KiB per group, reused only after
                # committed rows of the preceding wave have drained.
                start=max(free[b],w_end,drained[b]-4107)
                if start<released[slot] or start+4107<drained[b] or tag[b]!=w:
                    raise ValueError('resource collision')
                free[b]=start+EXEC+stall
                sink=max(sink,free[b])+write_time
                drained[b]=sink
                commands+=size
        released[slot]=max(free)
    if commands!=groups*p['rounds']*waves or loads+hits!=commands:
        raise ValueError('missing work')
    return dict(cycles=sink,a_loads=loads,hits=hits,commands=commands,source_B=loads*A_BYTES)


def sweep(old,policy='reverse',ports=4,stall=0):
    if (old['rows'],old['clusters'],old['output_B_per_cycle'])!=(8,256,256):
        raise ValueError('fixed floorplan requires 8 rows, 256 clusters and 256 B/cycle output')
    total=loads=hits=commands=0
    for p in old['stages']:
        stage=phase(p,policy,ports,stall)
        total+=stage['cycles']*p['repeats']
        loads+=stage['a_loads']*p['repeats']
        hits+=stage['hits']*p['repeats']
        commands+=stage['commands']*p['repeats']
    source=loads*A_BYTES
    if source<old['activation_source_B']:
        raise ValueError('below compulsory traffic')
    cycles=total+old['kv_lookup_cycles']+old['serial_merge_cycles']
    return dict(policy=policy,ports=ports,stall_per_wave=stall,cycles=cycles,
                modeled_ms=cycles*1000/HZ,activation_source_B=source,loads=loads,hits=hits,
                activation_multiplier=source/old['activation_source_B'],
                weight_source_B=old['weight_source_B'],commands=commands,
                extra_activation_B=source-old['activation_source_B'],
                fill_bandwidth_GBps=source*HZ/cycles/1e9,
                output_staging_B=32*4096)


def report():
    old=prefill()
    if old!=json.loads((OUT/'array_multicast.json').read_text())['default']:
        raise ValueError('prefill baseline drift')
    scenarios=[sweep(old,x) for x in ('linear','barrier','reverse')]
    scenarios+=[sweep(old,ports=n) for n in (2,1)]+[sweep(old,stall=128)]
    best=scenarios[2]
    # Budget for a shared source supplying repeated local activations.
    # Treat 1 pJ/byte as a unit conversion, never as a measured energy.
    old_ms=old['modeled_with_serial_merge_ms']
    return dict(script_sha256=digest(Path(__file__)),baseline_ms=old_ms,
                baseline_activation_B=old['activation_source_B'],prefill=scenarios,
                additional_uJ_per_pJ_per_extra_byte=best['extra_activation_B']/1e6,
                decode_ms=replay(8,0)['modeled_ms'],decode_local_B=8*(784+36)*1024,
                prefill_local_B=32*(784+36)*1024,includes_attention_math=False,
                examples=[dict(allowed=xs,assignment=assign_resident(xs)) for xs in
                          ([17,34],[17,1],[1,16],[1,1],[255]*4,[255]*5)])


if __name__=='__main__':
    result=report()
    write(OUT/'edge_schedule.json',result)
    for s in result['prefill']:
        print(s['policy'],s['ports'],s['stall_per_wave'],s['modeled_ms'],s['activation_source_B'])
