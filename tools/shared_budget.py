"""Substitute vendor memory access energies into the eight-cluster comparison."""
import argparse
import json
from math import isfinite
from .shared_common import OUT

FIELDS=('read_code_pJ','read_scale_pJ','write_code_pJ','write_scale_pJ','background_mW')


def window_nJ(program,cycles):
    """One 32-token W tile round plus one A fill. Background excludes access energy."""
    if set(program)!=set(FIELDS) or any(type(x) not in (int,float) or x<0 or not isfinite(x)
                                         for x in program.values()):
        raise ValueError('nonnegative finite energies for one complete A store required')
    if type(cycles)!=int or cycles<17513:
        raise ValueError('short window')
    r,s,w,t,b=(program[k] for k in FIELDS)
    return (16384*r+2048*s+1024*w+128*t+cycles*4*b)/1000


def compare(program,energy,layer=0,rc='nominal'):
    if layer not in (0,17) or rc not in ('nominal','double_rc'):
        raise ValueError('unsupported activity or RC scenario')
    private=window_nJ(program,17513)*8
    lines=[]
    for entry in [*energy['selected'].values(),*energy['direct']]:
        n=entry.get('n',8)
        relay='n' in entry
        if not entry[rc]:
            continue
        e,=[t for t in entry[rc] if t['layer']==layer]
        memory=window_nJ(program,17517 if relay else 17513)*(8//n)
        lines.append(dict(n=n,relay=relay,buffer=entry['buffer'],spacing_limit_um=entry['spacing_um'],
                          private_memory_nJ=private,shared_memory_nJ=memory,
                          incremental_transport_nJ=e['extra_nJ'],
                          activation_saving_nJ=private-memory-e['extra_nJ']))
    return lines


def utilization(energy,layer=0,rc='nominal',held_cycles=0):
    """Charge all eight ungated X4 endpoints even with a sparse command mask.

    Idle private groups do not read, and stop toggling their local data buses.
    Both designs take the same wall time. Include repeater standby during
    holds, but not unrelated leakage, hidden PE toggles or clock distribution.
    """
    if type(held_cycles)!=int or held_cycles<0 or rc not in ('nominal','double_rc'):
        raise ValueError('bad stress scenario')
    def trace(entry):
        item,=[row for row in entry[rc] if row['layer']==layer]
        return item
    direct,=[e for e in energy['direct'] if (e['buffer'],e['spacing_um'])==('BUF_X4',528)]
    x=trace(direct)
    base=trace(energy['selected']['8'])
    endpoint=(base['private_wire_nJ']+base['common_projection_pin_nJ'])/8
    static=x['buf_leak_nJ']*held_cycles/17513
    rows=[]
    for n in range(1,9):
        delta=x['extra_nJ']+(8-n)*endpoint+static
        reads=(n-1)*16384
        rows.append(dict(active_clusters=n,extra_nJ=delta,avoided_code_reads=reads,
                         read_threshold_pJ=delta*1000/reads if reads else None))
    return rows


if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__)
    for field in FIELDS:
        ap.add_argument('--'+field.replace('_','-').lower(),dest=field,type=float,required=True)
    ap.add_argument('--layer',type=int,default=0)
    ap.add_argument('--double-rc',action='store_true')
    ap.add_argument('--direct-active',type=int,choices=range(1,9),
                    help='X4 branch with this many of the eight clusters active')
    ap.add_argument('--held-cycles',type=int,default=0,help='static hold cycles, X4 only')
    args=ap.parse_args()
    params={k:getattr(args,k) for k in FIELDS}
    window_nJ(params,17513)
    evidence=json.loads((OUT/'shared_energy.json').read_text())
    corner='double_rc' if args.double_rc else 'nominal'
    if args.direct_active:
        result=utilization(evidence,args.layer,corner,args.held_cycles)[args.direct_active-1]
        # Private standby on all eight memories. Access terms on active windows only.
        avoided=(args.direct_active-1)*window_nJ(dict(params,background_mW=0),17513)
        avoided+=7*params['background_mW']*(17513+args.held_cycles)*4/1000
        result.update(held_cycles=args.held_cycles,activation_saving_nJ=avoided-result['extra_nJ'])
    elif args.held_cycles:
        ap.error('--held-cycles requires --direct-active')
    else:
        result=compare(params,evidence,args.layer,corner)
    print(json.dumps(result,indent=2,allow_nan=False))
