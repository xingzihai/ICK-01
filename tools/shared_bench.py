"""A cycle- and bit-exact cluster comparison, one fixture and one scoreboard."""
import argparse
from hashlib import sha256
from pathlib import Path
import os
import tempfile
import numpy as np
from .shared_common import BUILD,OUT,TB,SOURCES,ROOT,write,digest,rtl_id,run,verilator
from .shared_fixtures import load
from .array_dispatch import encode_reference


def packets(folder,items):
    q,s,a,t,y=items
    with (folder/'w.hex').open('w') as f:
        for block,scales in zip(q,s,strict=True):
            packed=encode_reference(block,scales)
            for g in range(512):
                word=packed[98*g:98*g+98]
                for i in range(8):
                    val=word[i*12:i*12+12]+(word[96:] if i==0 else bytes(2))
                    f.write(val[::-1].hex()+'\n')
    with (folder/'a.hex').open('w') as f, (folder/'y.hex').open('w') as gold:
        for wave in range(4):
            sl=slice(wave*8,wave*8+8)
            for g in range(32):
                for beat in range(8):
                    val=a[sl,g,16*beat:16*beat+16].tobytes()
                    val+=t[sl,g].tobytes() if beat==0 else bytes(32)
                    f.write(val[::-1].hex()+'\n')
        for part in y:
            for wave in range(4):
                for output in part[wave*8:wave*8+8].T:
                    gold.write(output.tobytes()[::-1].hex()+'\n')


def simulate(folder,n,relay,private,short,macro):
    files=SOURCES if not private else SOURCES[:-3]+[ROOT/'rtl/ick_array.sv']
    defs=(['-DICK_ARRAY_MACROS'] if macro else [])+(['-DPRIVATE'] if private else [])
    if short:
        ivl=os.environ.get('IVL_DIR')
        run(['iverilog',*(['-B',ivl] if ivl else []),'-g2012',*defs,
             '-DSHORT','-s','shared_tb',f'-Pshared_tb.N={n}',f'-Pshared_tb.RELAY={relay}',
             '-o','sim',*files,TB],folder)
        return run(['vvp',*(['-M',ivl] if ivl else []),'sim'],folder,timeout=480)
    exe,env=verilator()
    params=[f'-GN={n}',f"-GRELAY=1'b{relay}"]
    if not private:
        run([exe,'--lint-only','-Wall','-Wno-DECLFILENAME',*defs,*params,'--top-module',
             'ick_shared_array',*files],folder,env)
    run([exe,'--binary','--timing','-j','4',*defs,*params,'--top-module','shared_tb',
         *files,TB],folder,env,timeout=540)
    return run([folder/'obj_dir/Vshared_tb'],folder,env,timeout=400)


def validate(log,output,y,n,relay,private,short):
    jobs=[]
    for line in log.splitlines():
        if line.startswith('DONE '):
            fields='index tokens mask mode cycles first first_lane_end barrier a_reads preload input_hold rise fall'.split()
            jobs.append(dict(zip(fields,map(int,line.split()[1:]),strict=True)))
    mask=(1<<n)-1
    if private:
        expected=[(32,1,0)]*8
    elif short:
        expected=[(9,mask,2)]
    else:
        expected=[(32,mask,0),(32,mask,1),(9,mask,2),(31,mask//3,3),(1,mask,0),(4,mask,0)]
        if f'ABORTED {16*n}' not in log.splitlines():
            raise ValueError('missing abort exercise')
    if [(j['tokens'],j['mask'],j['mode']) for j in jobs]!=expected:
        raise ValueError('missing command coverage')
    want={}
    for i,j in enumerate(jobs):
        waves=(j['tokens']+7)//8
        ideal=1+(4122+relay)*waves
        if (i!=j['index'] or j['a_reads']!=4096*waves or
                j['preload']!=(4096 if i==0 and not short and not private else 0) or
                j['cycles']<ideal or (j['mode']==0 and
                (j['cycles']!=ideal or j['first']!=4107+relay))):
            raise ValueError(f'cycle mismatch {j}')
        j['extra_cycles']=j['cycles']-ideal
        if j['mode']==1 and (j['barrier']-j['first_lane_end']!=1024 or j['extra_cycles']!=1024):
            raise ValueError('blocked drain affected other sinks')
        for lane in range(n):
            if not (j['mask']>>lane)&1:
                continue
            b=i if private else (7-lane if i in (1,3) else lane)
            for k in range(waves*16):
                start=8*(k//16)
                length=min(8,j['tokens']-start)
                val=y[b,start:start+length,k%16].tobytes()+bytes(4*(8-length))
                want[i,b,k]=((1<<length)-1,val)
    total=sum(m.bit_count() for m,_ in want.values())
    main=np.zeros_like(y)
    for row in output.splitlines():
        i,b,k,mask_hex,packet=row.split()
        i,b,k=map(int,(i,b,k))
        val=bytes.fromhex(packet)[::-1]
        if want.pop((i,b,k),None)!=(int(mask_hex,16),val):
            raise ValueError('bad handshake, duplicate or wrong result')
        if (i==0 or private) and not short:
            start=8*(k//16)
            main[b,start:start+8,k%16]=np.frombuffer(val,dtype='<f4')
    if want:
        raise ValueError('missing output')
    primary=None
    if not short:
        count=8 if private else n
        if main[:count].tobytes()!=y[:count].tobytes():
            raise ValueError('wrong real block')
        primary=sha256(main[:count].tobytes()).hexdigest()
    return dict(jobs=jobs,matched_outputs=total,main_sha256=primary,
                abort_after_provisional_rows=0 if private or short else 16*n)


def bench(n,relay,private,short,macro,real):
    if n not in (1,2,4,8) or (private and (n!=1 or relay or short)) or (not private and n==1):
        raise ValueError('select 2/4/8 clusters or --private -n 1 --relay 0')
    BUILD.mkdir(parents=True,exist_ok=True)
    data=load(real)
    src=rtl_id()
    with tempfile.TemporaryDirectory(dir=BUILD) as d:
        folder=Path(d)
        packets(folder,data)
        log=simulate(folder,n,relay,private,short,macro)
        print(log,flush=True)
        text=(folder/'observed.txt').read_text()
        info=validate(log,text,data[-1],n,relay,private,short)
    if src!=rtl_id():
        raise ValueError('changed source')
    return dict(n=n,relay=relay,private=private,short=short,macro=macro,
                rtl_sha256=src,original_top_sha256=digest(ROOT/'rtl/ick_array.sv'),
                bench_sha256=digest(TB),script_sha256=digest(Path(__file__)),
                npz_sha256=digest(real),trace_sha256=sha256(text.encode()).hexdigest(),**info)


if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('-n',type=int,default=8)
    ap.add_argument('--private',action='store_true')
    ap.add_argument('--short',action='store_true')
    ap.add_argument('--inferred',action='store_true')
    ap.add_argument('--relay',type=int,choices=[0,1],default=1)
    ap.add_argument('--real',type=Path,default=BUILD/'real.npz')
    args=ap.parse_args()
    r=bench(args.n,args.relay,args.private,args.short,not args.inferred,args.real)
    label='private' if args.private else f'n{args.n}_r{args.relay}'
    suffix=('_short' if args.short else '')+('_inferred' if args.inferred else '')
    write(OUT/f'shared_{label}{suffix}.json',r)
