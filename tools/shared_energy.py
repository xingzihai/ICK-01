"""Separate activation transport cost from unknown production SRAM access energy."""
import argparse
from collections import defaultdict
import json
from math import hypot,log
from pathlib import Path
from .shared_common import ROOT,OUT,write,digest
from .shared_power import load_buffers,sram_output,load_leaf
from .shared_pins import loads
from .shared_route import topology,assign

V=1.1
WINDOW=1024+16493
SAMPLES=16384
CAPTURE=1280


def tree_cost(tree,b,leaf,kind,factor):
    """Linear RC pi branch slew proxy, Liberty lookup per driver and edge.

    The STA evidence is separate. Sum all fanout loads at the driving gate;
    integrate half-CV^2 loss per transition. Exclude the macro internals.
    """
    seen=set()
    stack=[('root',None,None)]
    wire=buf_in=mux=0.
    internal={'rise':0.,'fall':0.}
    while stack:
        node,rise,fall=stack.pop()
        if node in seen:
            raise ValueError('loop or duplicated route')
        seen.add(node)
        if node.startswith('q'):
            mux+=leaf
            continue
        edges=tree[node]
        cap=0.
        for e in edges:
            cw=e['c_ff']*factor
            wire+=cw
            cap+=cw
            if e['dst'].startswith('q'):
                cap+=leaf
            else:
                cap+=b.cin_fF
                buf_in+=b.cin_fF
        if node=='root':
            _,rise=sram_output(cap,kind)
            fall=rise
        else:
            _,rise,er=b.lookup(rise,cap,'rise')
            _,fall,ef=b.lookup(fall,cap,'fall')
            internal['rise']+=er
            internal['fall']+=ef
        for e in edges:
            c=leaf if e['dst'].startswith('q') else b.cin_fF
            tau=e['r_ohm']*factor*(c+0.5*e['c_ff']*factor)*1e-6
            step=tau*log(7/3)
            stack.append((e['dst'],hypot(rise,step),hypot(fall,step)))
    if seen!=set(tree)|{e['dst'] for edges in tree.values() for e in edges}:
        raise ValueError('disconnected route')
    return dict(wire_fF=wire,buffer_pin_fF=buf_in,mux_pin_fF=mux,internal_fJ=internal)


def edges(trace):
    return [(x,up+down,up,down) for x in ('code','scale')
            for up,down in [(trace['read_edges'][x]['rise'],trace['read_edges'][x]['fall'])]]


def energy(n,b,tree,trace,relay,leaf,pins,factor=1):
    copies=8//n
    idle=trace['proxy']['extra_ungated_hold_cycle_nJ']
    macro=trace['proxy']['single_nJ']['total']
    # The same projection input capacitances switch once at each of eight
    # endpoints in both designs. They cancel in the comparison.
    projection=sum(
        c*sum(v) for c,v in zip(pins,zip(*(trace['bits']['code'][edge]+trace['bits']['scale'][edge]
                                    for edge in ('rise','fall'))),strict=True))*8*.5*V*V*1e-6
    wire=buf_pin=mux_pin=internal=0.
    for kind,count,up,down in edges(trace):
        per=tree_cost(tree,b,leaf,kind,factor)
        cv2=copies*count*.5*V*V*1e-6
        wire+=per['wire_fF']*cv2
        buf_pin+=per['buffer_pin_fF']*cv2
        mux_pin+=per['mux_pin_fF']*cv2
        internal+=copies*(up*per['internal_fJ']['rise']+down*per['internal_fJ']['fall'])*1e-6
    leak=(len(tree)-1)*copies*CAPTURE*b.leak_nW*4*WINDOW*1e-9
    private_c=sum(e['c_ff'] for v in topology(1,'private').values() for e in v)
    private_wire=8*sum(e[1] for e in edges(trace))*.5*V*V*private_c*factor*1e-6
    transport=wire+buf_pin+mux_pin+internal+leak+8*relay['relay_nJ']
    delta=transport-private_wire
    avoided=(8-copies)*SAMPLES
    threshold=delta*1000/avoided
    # Exclude SRAM write and standby benefits in this break-even question.
    return dict(layer=trace['layer'],wire_nJ=wire,buf_input_nJ=buf_pin,buf_internal_nJ=internal,
                buf_leak_nJ=leak,relay_nJ=8*relay['relay_nJ'],mux_input_nJ=mux_pin,
                common_projection_pin_nJ=projection,private_wire_nJ=private_wire,
                transport_nJ=transport,extra_nJ=delta,avoided_code_reads=avoided,
                break_even_pJ_per_avoided_read=threshold,
                sensitivity_net_saving_nJ={str(p):p*avoided/1000-delta for p in (10,25,50,100)},
                private_fake_total_nJ=8*macro+private_wire+projection,
                shared_fake_total_nJ=copies*(macro+4*idle)+transport+projection,
                extra_per_blocked_cycle_nJ=8*relay['per_extra_idle_cycle_nJ']+leak/WINDOW,
                stall_1024_break_even_pJ=(delta+1024*(8*relay['per_extra_idle_cycle_nJ']+leak/WINDOW))*1000/avoided)


def direct_energy(b,tree,trace,pins,factor):
    """Direct broadcast terminates on actual standard-cell input pins.

    Endpoint charging already occurs in the private baseline. Buffer LUT
    energies depend on the pin load, so use each bit's actual capacitance.
    """
    from functools import lru_cache
    @lru_cache(None)
    def arc(kind,load):
        return tree_cost(tree,b,load,kind,factor)
    internal=wire=input_energy=0.
    private_cap=sum(e['c_ff'] for v in topology(1,'private').values() for e in v)
    for i,load in enumerate(pins):
        kind='code' if i<1024 else 'scale'
        transitions=trace['bits'][kind]
        cost=arc(kind,load)
        for edge in ('rise','fall'):
            count=transitions[edge][i if i<1024 else i-1024]
            cv2=count*.5*V*V*1e-6
            wire+=cv2*(cost['wire_fF']-8*private_cap*factor)
            input_energy+=cv2*cost['buffer_pin_fF']
            internal+=count*cost['internal_fJ'][edge]*1e-6
    leak=(len(tree)-1)*CAPTURE*b.leak_nW*4*(WINDOW-4)*1e-9
    total=internal+wire+input_energy+leak
    return dict(layer=trace['layer'],wire_delta_nJ=wire,buf_input_nJ=input_energy,
                buf_internal_nJ=internal,buf_leak_nJ=leak,extra_nJ=total,
                break_even_pJ_per_avoided_read=total*1000/(7*SAMPLES),
                sensitivity_net_saving_nJ={str(p):p*7*SAMPLES/1000-total for p in (10,25,50,100)})


def select(candidates):
    eligible=[r for r in candidates if r['passes_both_rc'] and r['nominal']]
    if not eligible:
        raise ValueError('no route survives sensitivity')
    return min(eligible,key=lambda r:(max(e['extra_nJ'] for e in r['nominal']),
                                      r['area_sum_um2']))


def analyze(lib):
    reports=('shared_map','shared_relay','shared_route_timing','shared_power')
    maps,relay,sta,power=[json.loads((OUT/(f+'.json')).read_text()) for f in reports]
    refs={f+'.json':digest(OUT/(f+'.json')) for f in reports}
    buffers=load_buffers(lib)
    pin=load_leaf(lib)['mux_B_fF']
    caps=loads(lib)
    all_cases=defaultdict(list)
    for r in sta['cases']:
        if r['n']>1:
            all_cases[r['n'],r['buffer'],r['spacing_um']].append(r)
    private,=[d for d in maps['cases'] if d['baseline']]
    area=private['eight_cluster_um2']
    candidates=[]
    for (n,buf,spacing),checks in sorted(all_cases.items()):
        if {(r['kind'],r['rc_scale']) for r in checks}!={(k,f) for k in ('code','scale') for f in (1,2)}:
            raise ValueError('missing timing scenario')
        b=buffers[buf]
        mapped,=[m for m in maps['cases'] if m['n']==n and m['relay']]
        tree=topology(n,'shared',spacing_um=spacing,buffer=buf)
        layout=assign(n,'shared',spacing_um=spacing,buffer=buf)
        copies=8//n
        count=layout['buffers']*copies
        total=mapped['eight_cluster_um2']+count*b.area_um2
        case=dict(n=n,buffer=buf,spacing_um=spacing,buffers=count,
                  footprint_mm2=layout['footprint_mm2']*copies,wire_pF=layout['wire_cap_pf']*copies,
                  layout_sha256=layout['assignment_sha256'],area_sum_um2=total,
                  area_saved_fraction=1-total/area,
                  passes_both_rc=all(r['passes'] for r in checks),
                  worst_setup_ns=min(r['setup_ns'] for r in checks),
                  worst_hold_ns=min(r['hold_ns'] for r in checks))
        for scale,tag in ((1,'nominal'),(2,'double_rc')):
            ok=all(r['passes'] for r in checks if r['rc_scale']==scale)
            case[tag]=[energy(n,b,tree,t,s,pin,caps,scale)
                       for t,s in zip(power['traces'],relay['traces'],strict=True)] if ok else []
        candidates.append(case)
    selected={str(n):select([c for c in candidates if c['n']==n]) for n in (2,4,8)}
    direct,=[m for m in maps['cases'] if m['n']==8 and not m['relay']]
    direct_cases=[]
    for buf,spacing in [('BUF_X2',320),('BUF_X4',528),('BUF_X8',528)]:
        tree=topology(8,'shared',spacing_um=spacing,buffer=buf)
        b=buffers[buf]
        total=direct['eight_cluster_um2']+(len(tree)-1)*CAPTURE*b.area_um2
        d=dict(buffer=buf,spacing_um=spacing,area_sum_um2=total,area_saved_fraction=1-total/area)
        for factor,k in ((1,'nominal'),(2,'double_rc')):
            try:
                d[k]=[direct_energy(b,tree,t,caps,factor) for t in power['traces']]
            except ValueError as error:
                if 'lookup outside characterized range' not in str(error):
                    raise
                d[k]=[]
                d[k+'_error']=str(error)
        direct_cases.append(d)
    return dict(direct=direct_cases,sources=refs,script_sha256=digest(Path(__file__)),voltage_V=V,
                baseline_area_sum_um2=area,baseline_sram_B=private['eight_cluster_sram_B'],
                period_ns=4,window_cycles=WINDOW,
                selection='minimize worst extra nJ over two inputs among paths passing both RC corners',
                selected=selected,candidates=candidates,production_measurement=False,
                excludes=['global control and clock tree wires','power grid and other signals',
                          'DMA source transport','unmodeled local stubs, glitches, coupling',
                          'W and projection arithmetic','production memory access energy'])


if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--lib',type=Path,default=ROOT/'build/pe/deps/verified.lib')
    result=analyze(ap.parse_args().lib)
    write(OUT/'shared_energy.json',result)
    for n,c in result['selected'].items():
        print(n,c['buffer'],c['spacing_um'],c['area_saved_fraction'],
              [e['break_even_pJ_per_avoided_read'] for e in c['nominal']])
