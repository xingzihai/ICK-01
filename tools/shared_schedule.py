"""Replay eight-way sharing on the bounded v0.5 schedule and a stalled output bus."""
import json
from pathlib import Path
from .shared_common import OUT,write,digest
from .array_schedule import HZ, divup
from .decode_schedule import Fabric, simulate, transfer, A_GROUPS,A_BYTES,A_LINE


def drain(members,slots,ready_mask,first=0):
    """Each entry in slots is a mask for one cycle, repeated when necessary."""
    queues=[16 if members&(1<<i) else 0 for i in range(8)]
    if not members or not slots or len(ready_mask)!=8 or not 0<=first<len(slots):
        raise ValueError('invalid sink')
    if not all(any((sample>>i)&1 for sample in slots) or not depth for i,depth in enumerate(queues)):
        raise ValueError('permanently blocked receiver')
    finish=[0]*8
    for t in range(max(ready_mask)+len(slots)*16):
        grant=slots[(t+first)%len(slots)]
        for i,depth in enumerate(queues):
            if depth and grant&(1<<i) and t>=ready_mask[i]:
                queues[i]-=1
                if queues[i]==0:
                    finish[i]=t+1
        if not any(queues):
            return finish
    raise ValueError('unbounded sink progress')


def sink_study(n=8,relay=1):
    cases=[]
    for ports in (1,2,4,8):
        if ports>n:
            continue
        masks=[((1<<ports)-1)<<s for s in range(0,n,ports)]
        for delay in (0,1024):
            start=4107+relay
            waves=[]
            for w in range(4):
                held=[delay if i==0 and w==0 else 0 for i in range(8)]
                done=drain((1<<n)-1,masks,held,(start-1)%len(masks))
                waves.append(max(done))
                end=start+max(done)
                start=end+4106+relay
            cases.append(dict(ports=ports,stall_first=delay,wave_drains=waves,cycles=end,
                              extra_cycles=end-1-4*(4122+relay)))
    return cases


def replay(n,relay,fanout=1,blocked=0,bandwidth_pct=100):
    """Replay one four-request step. No simultaneous demand for two activation tags."""
    if n not in (1,2,4,8) or fanout not in (1,2,4,8) or blocked<0:
        raise ValueError('unsupported sharing')
    hw=Fabric(ext_Bps=191139200000*bandwidth_pct//100)
    trace=[]
    previous=simulate(hw,trace.append)
    a=transfer(divup(64//n,fanout),A_GROUPS,A_BYTES//A_GROUPS,A_LINE,hw.a_ports,hw.act_Bps)
    end=trace[0]['weight'][0]
    issue=0
    groups=0
    fills=0
    for i,t in enumerate(trace):
        if t['clusters']%n or t['first_tile']%n:
            raise ValueError('partial W group')
        groups+=t['clusters']//n
        start_w=issue+1 if i else end
        ready_w=start_w+t['weight'][1]-t['weight'][0]
        if t['kv']:
            end=max(end,ready_w)+t['kv'][1]-t['kv'][0]
        if t['merge']:
            end+=t['merge'][1]-t['merge'][0]
        if t['activation']:
            end+=a.ready
            fills+=1
        issue=max(end,ready_w)
        end=issue+4123+relay+blocked+t['end']-t['retire']
        if n==1 and not relay and fanout==8 and not blocked and end!=t['end']:
            raise ValueError('v0.5 replay drift')
    count=previous['counts']
    return dict(n=n,relay=relay,load_fanout=fanout,extra_stall_each_round=blocked,
                ext_percent=bandwidth_pct,physical_fills=fills*(64//n),
                activation_fill_B=fills*(64//n)*A_BYTES,activation_source_B=fills*a.groups*a.stripe_B,
                activation_cycles=a.ready,group_commands=groups,external_B=count['external_B'],
                local_sram_B=(64*98+64//n*132)*1024,cycles=end,modeled_ms=end*1e3/HZ)


def prefill_summary(n,relay):
    previous=json.loads((OUT/'array_multicast.json').read_text())['default']
    # One column consists of eight clusters with the same activation tag.
    # All non-head stages use 32 columns. The head uses one column.
    cycles=0
    groups=0
    local=0
    for p in previous['stages']:
        head=p['op']=='lm_head'
        waves=1 if head else 4
        columns=1 if head else 32
        count=p['rounds']
        # Plane sizes are exact multiples of eight tiles for Qwen3-8B.
        tx=8*columns*waves*512//previous['output_B_per_cycle']
        base=1+waves*(4122+relay)
        if tx>4106 or p['w_dma_per_round']+1>base:
            raise ValueError('prefetch or output drain no longer hidden')
        phase=max(p['a_dma_per_phase'],p['w_dma_per_round'])+base*count+tx
        cycles+=p['repeats']*phase
        groups+=p['repeats']*columns*(8//n)*count
        local+=p['repeats']*columns*(8//n)*waves*A_BYTES
    if not relay and cycles!=previous['projection_and_drain_cycles']:
        raise ValueError('barrier replay mismatch')
    return dict(n=n,relay=relay,activation_fill_B=local,group_commands=groups,
                activation_source_B=previous['activation_source_B'],
                local_sram_B=(256*98+256//n*132)*1024,
                cycles=cycles,modeled_with_serial_merge_ms=1000*(
                    cycles+previous['kv_lookup_cycles']+previous['serial_merge_cycles'])/HZ)


def report():
    return dict(script_sha256=digest(Path(__file__)),drain=sink_study(),
                direct=dict(drain=sink_study(relay=0),prefill=prefill_summary(8,0),
                            decode=[replay(8,0,blocked=k) for k in (0,128,1024)]+[
                                replay(8,0,bandwidth_pct=90)]),
                baseline=replay(1,0,8),decode=[replay(n,1,max(1,8//n)) for n in (2,4,8)],
                decode_experiments=[replay(8,0),replay(8,1,8),replay(8,1,blocked=128),
                                    replay(8,1,blocked=1024),replay(8,1,bandwidth_pct=90)],
                prefill=[prefill_summary(n,int(n!=1)) for n in (1,2,4,8)],
                end_to_end=False)


if __name__=='__main__':
    r=report()
    write(OUT/'shared_schedule.json',r)
    print(r['decode'][-1],r['prefill'][-1])
