"""IHP functional replay of the two-edge local W/A issue pipelines."""
from hashlib import sha256
from pathlib import Path
import json
import os
import numpy as np

from .shared_common import ROOT,OUT,digest,run,verilator,write
from . import silicon_rtl as base
from .edge_bench import JOBS, CROSS
from .silicon_capacity import require

BUILD=ROOT/'build/pipe/rtl'
TB=ROOT/'tests/pipe_tb.sv'
FILES=[ROOT/'rtl'/(s+'.sv') for s in ('pe04','ick_pipe_reduce','ick_pipe_projection',
       'ick_pipe_weight_store','ick_silicon_selective_store','ick_edge_gate','ick_pipe_lane','ick_pipe_array')]
EXTRA=[(1,2,129,False),(0,3,165,False),(2,6,66,False),(3,7,255,False)]


def simulate(short):
    d=BUILD/('cross' if short else 'full')
    d.mkdir(parents=True,exist_ok=True)
    model=base.models(base.PDK)
    require({p.name:digest(p) for p in model}==base.PINNED,'wrong models')
    base.packets(d,base.load(base.FIXTURE))
    if short:
        log=base.icarus(d,model,TB.stem,[*FILES,TB],['-DSHORT'])
    else:
        exe,env=verilator()
        run([exe,'--binary','--timing','-j','2','-DFUNCTIONAL','-DSYNTHESIS',
             '--top-module',TB.stem,*model,*FILES,TB],d,env,timeout=1200)
        log=run([d/'obj_dir/Vpipe_tb'],d,env,timeout=720)
    (d/'run.log').write_text(log)
    print(log,flush=True)


PRIOR=OUT/'silicon_rtl.json'
FIELDS=('job wave tokens mask cycles compute_edges weight_edges activation_edges input_stalls '
        'blocked0 source_toggles local_toggles first last_take isolated_reads').split()
LEGACY_PACKET_SET='4b6e8e125d1c01b56e4fb8d8cfea3b6ea7d1368a3efe99d7a96821cc08940472'


def sources():
    paths=[*FILES,TB,PRIOR,Path(__file__).resolve(),ROOT/'tools/silicon_rtl.py',
           ROOT/'tools/edge_bench.py',ROOT/'tools/shared_bench.py',
           ROOT/'tools/array_dispatch.py',ROOT/'tools/shared_fixtures.py',OUT/'shared_fixtures.json']
    return {str(p.relative_to(ROOT)):digest(p) for p in paths}


def timing(short):
    """Independent expected events. Commands occupy edge 0, admission edge 1. Responses are
    available one edge later, consumed on edge +2, published at final +28."""
    # Count ticks from the admission edge. Add the command edge to
    # externally visible times; it does not perturb the random stream.
    rng=0x7b42e351
    def pulse():
        nonlocal rng
        rng=((rng<<1)&0xffffffff)|((rng^(rng>>31)^(rng>>21)^(rng>>1))&1)
        return rng
    for j,(w,n,m,spare) in enumerate(CROSS if short else JOBS+EXTRA):
        hold=j==(0 if short else 6)
        random=j in ((1,) if short else (9,10,15,17))
        sparse=not short and j in (14,16)
        tick=waits=blocks=0
        issued=set()
        while len(issued)<4096:
            tick+=1
            bits=pulse()
            allow=not random or (tick>37 and bits>>30!=0)
            if sparse:
                allow=((tick==1 or tick>12) and not (len(issued)==2048 and waits<30)
                       and not (len(issued)==4095 and waits<51))
            if allow:
                issued.add(tick)
            else:
                waits+=1
        first=tick+28
        count=m.bit_count()
        isolated=sum(t-1 not in issued and t+1 not in issued for t in issued)
        # The PE starts two cycles after the first request. A validated
        # frame uses 16 transfer clocks. Checked and publish cost two idle clocks.
        pe=count*(tick-min(issued)+40)
        active={c:16 for c in range(8) if (m>>c)&1}
        while active:
            tick+=1
            bits=pulse()
            ready=bits&255 if random else 255
            if tick<first: continue
            for c in list(active):
                if (not ((ready>>c)&1)) or (c==0 and hold and blocks<1024):
                    if c==0: blocks+=1
                    continue
                active[c]-=1
                if not active[c]: del active[c]
        # Commit occupies the edge following the final transfer.
        pulse()
        cycles=tick+3
        ac=count*4096
        wc=count*(len(issued|{t+1 for t in issued})+2)
        if not short and j==12:
            pe=wc=ac=8*cycles
        yield dict(job=j,wave=w,tokens=n,mask=m,cycles=cycles,compute_edges=pe,
                   weight_edges=wc,activation_edges=ac,input_stalls=waits,blocked0=blocks,
                   first=first+1,last_take=tick+1,isolated_reads=isolated)


def root_flips(a,t,w,n):
    sl=slice(w*8,w*8+n)
    words=[int.from_bytes(a[sl,g,i:i+16].tobytes()+t[sl,g].tobytes(),'little')
           for g in range(32) for i in range(0,128,16)]
    return sum((words[(k-1)%256]^words[k%256]).bit_count() for k in range(1,4096))


def evidence(short,fixture):
    _,_,a,t,y=fixture
    directory=BUILD/('cross' if short else 'full')
    lines=(directory/'run.log').read_text().splitlines()
    rows=[dict(zip(FIELDS,map(int,s.split()[1:]),strict=True)) for s in lines if s.startswith('WAVE ')]
    jobs=CROSS if short else JOBS+EXTRA
    expected={}
    for j,(r,(w,n,m,swap)) in enumerate(zip(rows,jobs,strict=True)):
        require(r['source_toggles']==root_flips(a,t,w,n),'A activity mismatch')
        for c in range(8):
            if (m>>c)&1:
                b=7-c if swap else c
                for k in range(16):
                    expected[j,b,k]=((1<<n)-1,y[b,w*8:w*8+n,k].tobytes()+bytes(4*(8-n)))
    actual=np.zeros_like(y)
    text=(directory/'observed.txt').read_text()
    legacy=[]
    for s in text.splitlines(keepends=True):
        j,b,k,mask,data=s.split()
        j,b,k=map(int,(j,b,k))
        raw=bytes.fromhex(data)[::-1]
        require(expected.pop((j,b,k),None)==(int(mask,16),raw),'packet mismatch, duplicate or bad tail')
        if j<len(JOBS): legacy.append(s)
        if not short and j<4:
            actual[b,j*8:j*8+8,k]=np.frombuffer(raw,'<f4')
    require(not expected and (short or actual.tobytes()==y.tobytes()),'missing FP32 output')
    prior=json.loads(PRIOR.read_text())['cross' if short else 'array']
    # Different ready timing can change inter-cluster interleaving. Compare
    # packet multisets; the testbench independently enforces per-cluster order.
    old=(base.BUILD/'cross' if short else base.BUILD)/'observed.txt'
    if old.exists() and digest(old)==prior['trace_sha256']:
        require(sorted(legacy)==sorted(old.read_text().splitlines(keepends=True)),'v0.8 output mismatch')
    return dict(jobs=rows,packets=len(text.splitlines()),
                matched=sum(n*m.bit_count()*16 for _,n,m,_ in jobs),
                legacy_packet_set_sha256=sha256(''.join(sorted(legacy)).encode()).hexdigest(),
                main_sha256=None if short else sha256(actual.tobytes()).hexdigest(),
                trace_sha256=sha256(text.encode()).hexdigest(),
                recovery=[s.split()[1:] for s in lines if s.startswith('RECOVERED ')],
                fault_idle=[dict(zip(('fault','failed','cycles','gated_edges'),
                                     map(int,s.split()[1:]),strict=True))
                            for s in lines if s.startswith('QUIET ')])


def analyze(array,cross):
    prior=json.loads(PRIOR.read_text())
    for short,part in enumerate((array,cross)):
        expected=prior['cross' if short else 'array']
        suite=CROSS if short else JOBS+EXTRA
        require(part['matched']==sum(n*m.bit_count()*16 for _,n,m,_ in suite) and
                part['packets']==sum(m.bit_count()*16 for _,_,m,_ in suite) and
                part['main_sha256']==expected['main_sha256'],'missing outputs or bad main matrix')
        for plan,r in zip(timing(short),part['jobs'],strict=True):
            require(all(r[k]==v for k,v in plan.items()),'timing or clock pulses')
            require(r['local_toggles']==r['source_toggles']*r['mask'].bit_count() and
                    r['source_toggles']>0,'activation activity')
    require(cross['trace_sha256']==prior['cross']['trace_sha256'] and
            array['legacy_packet_set_sha256']==LEGACY_PACKET_SET,'legacy packets')
    require(array['recovery']==[['BLOCKED','STALE','NONFINITE'],['PENDING'],['LIVE']] and
            array['fault_idle']==[dict(fault=e,failed=b,cycles=t,gated_edges=0)
                                  for e,b,t in [(38,1,256),(1,129,16),(2,36,16)]],
            'fault cleanup')
    legacy=sum(n*m.bit_count()*16 for _,n,m,_ in JOBS)
    require(legacy==prior['array']['matched']==6752 and array['matched']==8096,'job count')
    return dict(source_sha256=sources(),model_sha256=prior['model_sha256'],
                fixture_sha256=prior['array']['fixture_sha256'],array=array,cross=cross,
                issue_to_step_cycles=2,admission_cycles=1,commit_after_last_take_cycles=1,
                root_requests=4096*len(array['jobs']),
                local_steps=4096*sum(j['mask'].bit_count() for j in array['jobs']),
                legacy_fp32=legacy,extra_fp32=array['matched']-legacy,gate_count=24,
                legacy_packets_equal=True,signoff=False,measured_power=False)


def verify_bench(r):
    """Verify archived RTL provenance, data and cycle counts without the PDK."""
    for key,expected in [
            ('array','bb062854c28b1855674f9554799d6df36299f970bd217b4bc96baa0cf3bf5c35'),
            ('cross','8f6f4222581ceb16d62d53f3ce4c077daf8280a0d0a1ef3060ee76d38e19955b')]:
        require(sha256(json.dumps(r[key],sort_keys=True).encode()).hexdigest()==expected,
                'unexpected benchmark evidence')
    require(r==analyze(r['array'],r['cross']) and r['model_sha256']==base.PINNED,'stale report')
    return True


def report():
    before=sources()
    fixture=base.load(base.FIXTURE)
    simulate(False)
    array=evidence(False,fixture)
    simulate(True)
    cross=evidence(True,fixture)
    r=analyze(array,cross)
    require(digest(base.FIXTURE)==r['fixture_sha256'] and before==r['source_sha256'],'inputs changed')
    verify_bench(r)
    return r


if __name__=='__main__':
    os.environ['PATH']=str(ROOT/'build/eda/usr/bin')+os.pathsep+os.environ['PATH']
    result=report()
    write(OUT/'pipe_bench.json',result)
    print('full FP32',result['array']['matched'],'Icarus FP32',result['cross']['matched'])
