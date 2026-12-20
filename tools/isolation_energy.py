"""v0.7 conditional A broadcast. Liberty and RC estimates, excluding downstream logic."""
from argparse import ArgumentParser
from functools import lru_cache
import json
from math import hypot, isclose, log
from pathlib import Path
import re
import numpy as np
from .array_map import MACROS
from .shared_common import BUILD, OUT, ROOT, digest, write
from .shared_pins import loads
from .shared_power import (LIB, LIB_SHA, MEMDIR, FIXTURE, VOLTAGE, PERIOD_NS, _checked, _macro,
                           _section, _value, _numbers, load_buffers, load_leaf, sram_output,
                           verify_power)
from .shared_relay import _groups, _table
from .shared_route import topology

WIDTH = 1280
HEIGHT = 1484.
EDGES = ('rise', 'fall')
SIDES = ('b0','b3')
CV = .5 * VOLTAGE**2
SLEW = .05
# Each transition launches the same trace window, with SRAM output held during loading.
MASKS = ((255,255),(17,17),(1,1),(3,3),(15,15),(240,240),(15,240),(240,15),(255,15),(15,255))
TOKENS = (1,4,8,16,32)
# Energy components returned by the per-edge tree walk.
WIRE, INPUT, SINK, AND, BUFFER = range(5)
REPORTS = ('shared_power','shared_energy','shared_map','array_fixtures')


def _arc(pin, related, when=''):
    timing = _groups(pin.split('internal_power')[0], 'timing')[related,when]
    power = _groups(pin,'internal_power')[related,when]
    tables = {e: (_table(timing,'cell_'+e), _table(timing,e+'_transition'),
                  _table(power,e+'_power')) for e in EDGES}
    limit = _value(pin,'max_capacitance')
    def query(slew, cap, edge):
        if cap > limit:
            raise ValueError('output load exceeds Liberty limit')
        return tuple(f(slew,cap) for f in tables[edge])
    return query


def _cin(cell, pin):
    return _value(_section(cell,'pin',pin),'capacitance')


def clock_probe(src, leaf):
    """Isolated ICG sanity check. Do not infer the implementation of a clock domain."""
    cell = _section(src,'cell','CLKGATETST_X4')
    ck, gck = [_section(cell,'pin',p) for p in ('CK','GCK')]
    if 'latch_posedge_precontrol' not in cell:
        raise ValueError('unexpected ICG topology')
    hidden = _groups(ck,'internal_power')
    blocked = sum(_table(hidden['','!E & !SE & !GCK'],e+'_power')(SLEW) for e in EDGES)
    ck_pin = _cin(cell,'CK') * VOLTAGE**2
    on = []
    for cond in ('E & !SE','!E & SE','E & SE'):
        arc = _arc(gck,'CK',cond)
        for load in (30,100):
            r,f = [arc(SLEW,load,e) for e in EDGES]
            on.append(dict(when=cond, load_fF=load, rise_ns=r[0], fall_ns=f[0],
                           rise_slew_ns=r[1], fall_slew_ns=f[1], output_internal_fJ=r[2]+f[2],
                           output_net_fJ=load*VOLTAGE**2))
    # No disabled rising output arc. Closing after a passed edge can still incur one fall.
    close = _groups(gck.split('internal_power')[0],'timing')['CK','!E & !SE']
    if 'combinational_fall' not in close or 'cell_rise' in close:
        raise ValueError('unexpected closure arc')
    limits = {}
    for p in ('CK','E','SE'):
        pin = _section(cell,'pin',p).split('internal_power')[0]
        for sub in re.split(r'\btiming\s*\(\s*\)\s*{',pin)[1:]:
            typ = re.search(r'timing_type\s*:\s*(\w+)',sub)[1]
            # Alias labels only. _table checks the dimensions against actual axis lengths.
            sub = re.sub(r'(Setup|Hold)_3_3','Timing_7_7',sub).replace('Pulse_width_3','Hidden_power_7')
            for e in EDGES:
                if e+'_constraint' in sub:
                    limits[f'{p}_{typ}_{e}'] = _table(sub,e+'_constraint')(SLEW,SLEW)
    pin = _section(_section(src,'cell','DFF_X1'),'pin','CK')
    minima = []
    for state in leaf['ck_internal_by_state_fJ']:
        power = _groups(pin,'internal_power')['',state]
        grid = _numbers(_section(power,'rise_power','Hidden_power_7'),'index_1')
        minima.extend(sum(_table(power,e+'_power')(s) for e in EDGES) for s in grid)
    return dict(cell='CLKGATETST_X4', slew_ns=SLEW, area_um2=_value(cell,'area'),
                leak_nW=_value(cell,'cell_leakage_power'),
                pins_fF={p:_cin(cell,p) for p in ('CK','E','SE')},
                max_output_fF=_value(gck,'max_capacitance'), constraints_ns=limits,
                ck_input_fJ=ck_pin, blocked_internal_fJ=blocked, blocked_dynamic_fJ=ck_pin+blocked,
                enabled=on, closing_fall_ns_30fF=_table(close,'cell_fall')(SLEW,30),
                dff_ck_stable_fJ=leaf['ck_internal_by_state_fJ'],
                dff_ck_internal_min_fJ=min(leaf['ck_internal_by_state_fJ'].values()),
                dff_ck_grid_min_fJ=min(minima), dff_ck_pin_fJ=leaf['ck_net_fJ'])


def spine(height, taps, cin, factor, *, metal8=False):
    """Center-fed line. Unshared loads on one half beyond each segment determine its delay."""
    r,c = (.187501,.0945346) if metal8 else (1.5,.114168)
    r *= factor
    c *= factor
    pitch = height/taps
    end = pitch*(taps-1)/2
    pos = [pitch*(i+1 if taps%2 else i+.5) for i in range(taps//2)]
    prev = tau = 0.
    for i,x in enumerate(pos):
        dx = x-prev
        tau += r*dx*((len(pos)-i)*cin+c*(end-x+dx/2))*1e-6
        prev = x
    return 2*end*c+taps*cin, tau


def _advance(slew, tau):
    return hypot(slew,tau*log(7/3))


def _enable(src, leaf, b, root, a2, factor):
    """Cost per edge of one registered enable from DFF.Q through all 1280 A2 pins."""
    dff = _arc(_section(_section(src,'cell','DFF_X1'),'pin','Q'),'CK')
    stages = ((1,dff,(root.cin_fF+leaf['mux_A_fF'],0)),
              (1,root.lookup,spine(HEIGHT,5,b.cin_fF,factor,metal8=True)),
              (5,b.lookup,spine(HEIGHT/5,16,b.cin_fF,factor)),
              (80,b.lookup,spine(HEIGHT/80,16,a2,factor)))
    out = {}
    for edge in EDGES:
        t = internal = external = 0.
        slew = SLEW
        for n,lookup,(cap,tau) in stages:
            delay,slew,p = lookup(slew,cap,edge)
            t += delay + log(2)*tau
            slew = _advance(slew,tau)
            external += n*CV*cap
            internal += n*p
        out[edge] = dict(arrival_ns=t,slew_ns=slew,external_fJ=external,internal_fJ=internal)
    out['stage_cap_fF'] = [load for _,_,(load,_) in stages]
    out['stage_tau_ns'] = [tau for _,_,(_,tau) in stages]
    return out


def vectors(a,t,tokens):
    """Lane-padded command. Return each bit's within-command edges and endpoint states."""
    if not 1<=tokens<=32:
        raise ValueError('tokens outside one window')
    waves = (tokens+7)//8
    a,t = a.copy(), t.copy()
    a[tokens:] = 0
    t[tokens:] = 1.
    code = a.reshape(4,8,32,8,16).transpose(0,2,3,1,4).reshape(4,256,128).view('u1')
    scale = t.reshape(4,8,32).transpose(0,2,1).copy().view('u1').reshape(4,32,32)
    out = []
    for words in (code,scale):
        reads = np.repeat(words[:waves],16,axis=0).reshape(-1,words.shape[-1])
        bits = np.unpackbits(reads,axis=1,bitorder='little')
        out.append(np.stack(((bits[1:]>bits[:-1]).sum(axis=0),
                             (bits[1:]<bits[:-1]).sum(axis=0),bits[0],bits[-1])))
    return np.hstack(out).astype('int64')


def _sources(src, memdir):
    # Compact and old FakeRAMs have different clock-to-Q but identical stated slew tables.
    for kind in ('code','scale'):
        _macro(memdir,kind)
    name = 'fakeram45_256x16'
    narrow = _checked(memdir/(name+'.lib'),MACROS[name][1])
    out = _section(_section(narrow,'cell',name),'bus','rd_out')
    for edge in EDGES:
        slew = _section(out,edge+'_transition',name+'_mem_out_slew_template')
        if (_numbers(slew,'index_1')!=(5,500) or _numbers(slew,'values')!=(.009,.227) or
                _numbers(_section(out,'cell_'+edge,'scalar'),'values')!=(.204,)):
            raise ValueError('changed narrow macro')
    x1,x2 = [_section(src,'cell','MUX2_X'+k) for k in '12']
    output = _section(x2,'pin','Z')
    mux = [_arc(output,*key) for key in _groups(output,'internal_power')]
    def launch(layout,kind,cap,edge):
        t,s = sram_output(cap,kind)
        if kind=='scale':
            return t,s
        if layout=='narrow':
            return .204,s
        # Uncorrelated maxima over both data and bank-select arcs. The arrival
        # of the last MUX input is assumed at .302 ns, not a bank-select STA.
        arcs = [a(SLEW,cap,edge) for a in mux]
        return .302+max(x[0] for x in arcs),max(x[1] for x in arcs)
    return launch,dict(mux_old_max_fF=_value(_section(x1,'pin','Z'),'max_capacitance'),
                       mux_new_max_fF=_value(output,'max_capacitance'),
                       wide_resize_um2=1024*(_value(x2,'area')-_value(x1,'area')),
                       wide_resize_leak_nW=1024*(_value(x2,'cell_leakage_power')-
                                                _value(x1,'cell_leakage_power')))


def _tree_model(tree,b,gate,ctrl,cap_in,pins,factor,launch,layout):
    """Per-bit fJ arrays indexed by origin (direct, isolated, enable), side, edge, bit and term."""
    timing = {}
    def walk(node, load, slew, t, cost, role, edge):
        arcs = tree[node]
        caps = [load if e['dst'].startswith('q') else b.cin_fF for e in arcs]
        wire = sum(e['c_ff'] for e in arcs)*factor
        total = wire+sum(caps)
        is_and = role!='direct' and node in SIDES
        driver = gate[role] if is_and else b.lookup
        delay,out,p = driver(slew,total,edge)
        cost[WIRE] += CV*wire
        cost[AND if is_and else BUFFER] += p
        for e,c in zip(arcs,caps,strict=True):
            tau = e['r_ohm']*factor*(c+.5*e['c_ff']*factor)*1e-6
            arrival = t+delay+log(2)*tau
            s = _advance(out,tau)
            if e['dst'].startswith('q'):
                cost[SINK] += CV*c
                timing[role] = max(timing.get(role,0),arrival)
                timing['max_leaf_slew_ns'] = max(timing.get('max_leaf_slew_ns',0),s)
            else:
                cost[INPUT] += CV*c
                walk(e['dst'],load,s,arrival,cost,role,edge)

    @lru_cache(None)
    def path(role,side,edge,kind,load):
        e = tree['root'][side]
        if role=='enable':
            t,s = ctrl[edge]['arrival_ns'],ctrl[edge]['slew_ns']
        else:
            load_cap = sum(x['c_ff']*factor+cap_in[role] for x in tree['root'])
            t,s = launch(layout,kind,load_cap,edge)
            tau = e['r_ohm']*factor*(cap_in[role]+.5*e['c_ff']*factor)*1e-6
            t,s = t+log(2)*tau, _advance(s,tau)
        cost = [0.]*5
        walk(e['dst'],load,s,t,cost,role,edge)
        return cost

    if tuple(e['dst'] for e in tree['root']) != SIDES:
        raise ValueError('unexpected wing ordering')
    data = {role:np.array([[[path(role,i,e,'code' if k<1024 else 'scale',load)
                             for k,load in enumerate(pins)] for e in EDGES] for i in (0,1)])
            for role in ('direct','isolated','enable')}
    trunk = {role:CV*sum(e['c_ff']*factor+cap_in[role] for e in tree['root'])
             for role in ('direct','isolated')}
    return data,trunk,timing


def _overhead(src,leaf,b,b8,tree,cell):
    count = (len(tree)-1)*WIDTH
    ctl = {k:_section(src,'cell',k) for k in ('OR4_X2','AND2_X2','DFF_X1','MUX2_X1')}
    # Budget one synchronous clear AND, feedback MUX, mask OR and register per side.
    area = 2*(WIDTH*(_value(cell,'area')-b.area_um2)+85*b.area_um2+b8.area_um2+
              sum(_value(c,'area') for c in ctl.values()))
    leak = 2*(WIDTH*(_value(cell,'cell_leakage_power')-b.leak_nW)+85*b.leak_nW+b8.leak_nW+
              sum(_value(c,'cell_leakage_power') for c in ctl.values()))
    # Pessimistic state-leak sensitivity. Pair each changed driver with the same
    # data bit in the reference, and allow all remaining BUFs to clamp low.
    def leakage(name):
        c = _section(src,'cell',name)
        return {k[1]:_value(v,'value') for k,v in _groups(c,'leakage_power').items()}
    buf = leakage('BUF_X4')
    gate = leakage('AND2_X4')
    upper = 2*(85*max(buf.values())+max(leakage('BUF_X8').values())+
               sum(max(leakage(c).values()) for c in ctl))
    upper += 2*WIDTH*max(v-buf['!A' if when.startswith('!A1') else 'A'] for when,v in gate.items())
    upper += (count-2*WIDTH)*(buf['!A']-min(buf.values()))
    ck = 2*(leaf['ck_internal_fJ']+leaf['ck_net_fJ'])
    return dict(height_um=HEIGHT, replacement_cells=2*WIDTH, extra_area_um2=area,
                extra_leak_nW=leak, upper_extra_leak_nW=upper, pass_register_clocks_fJ=ck, enable_buffers=172,
                direct_per_cycle_nJ=count*b.leak_nW*PERIOD_NS*1e-9,
                extra_per_cycle_nJ=leak*PERIOD_NS*1e-9+ck*1e-6)


def wings(mask):
    if not 1<=mask<=255:
        raise ValueError('mask must be a legal nonempty membership')
    return bool(mask&15), bool(mask&240)


def _case(events,tokens,layer,model,ctrl,area,pins,factor,prior=None):
    costs,trunk,_ = model
    up,down,first,last = events
    live = np.stack((up+(first>last),down+(last>first)))
    # .sum() is per observed SRAM edge including the cyclic command boundary.
    totals = {k:np.einsum('sekc,ek->sc',costs[k],live)*1e-6 for k in ('direct','isolated')}
    last_edges = np.einsum('sekc,k->se',costs['enable'],last)*1e-6
    source = {k:cap*int(live.sum())*1e-6 for k,cap in trunk.items()}
    waves = (tokens+7)//8
    cycles = waves*(1+4122+256)
    reads = waves*4096
    fixed = cycles*area['direct_per_cycle_nJ']
    overhead = cycles*area['extra_per_cycle_nJ']
    direct = source['direct']+totals['direct'].sum()+fixed
    wire = sum(e['c_ff'] for v in topology(1,'private').values() for e in v)*factor
    private = CV*np.dot(np.asarray(pins)+wire,live.sum(axis=0))*1e-6
    if prior:
        # v0.6 excluded the unknown-to-first event and issued one 4-wave command.
        old = np.stack((up,down))
        old_cost = np.einsum('sekc,ek->',costs['direct'],old)
        old_local = 8*CV*np.dot(np.asarray(pins)+wire,old.sum(axis=0))
        old_delta = (old_cost+trunk['direct']*old.sum()-old_local)*1e-6
        old_delta += 17513*area['direct_per_cycle_nJ']
        if not isclose(old_delta,prior['extra_nJ'],abs_tol=1e-7):
            raise ValueError('v0.6 reference transport energy mismatch')
    masks = {}
    for old,new in MASKS:
        switch = hidden = data = 0.
        for i,(before,after) in enumerate(zip(wings(old),wings(new),strict=True)):
            if before!=after:
                # Gate the previous held word before the first SRAM response arrives.
                edge = ctrl['rise' if after else 'fall']
                switch += (edge['external_fJ']+edge['internal_fJ'])*1e-6 + last_edges[i,int(not after)]
            if after:
                data += totals['isolated'][i].sum()
            else:
                hidden += totals['isolated'][i,AND]
        n = new.bit_count()
        gated = source['isolated']+data+fixed+overhead+switch
        saved = direct-gated
        avoided = (n-1)*reads
        masks[f'{old:02x}>{new:02x}'] = dict(
            switch_nJ=switch, isolated_nJ=gated, saving_nJ=saved, saving_high_hidden_nJ=saved-hidden,
            avoided_reads=avoided,
            threshold_pJ=1000*(gated-n*private)/avoided if avoided else None)
    both = masks['ff>ff']['saving_nJ']
    one = min(masks[key]['saving_high_hidden_nJ'] for key in ('0f>f0','f0>0f'))
    # Allocate a return-to-full edge to each single-wing excursion as a stress case.
    one -= max(masks['0f>ff']['switch_nJ'],masks['ff>0f']['switch_nJ'])
    mix = max(0,-both/(one-both)) if one>0 else None
    # Budget 1024 more hold cycles per command with the pessimistic leakage state.
    stall = 1024*waves
    stress = (stall*area['extra_per_cycle_nJ']+(cycles+stall)*
              (area['upper_extra_leak_nW']-area['extra_leak_nW'])*PERIOD_NS*1e-9)
    upper_mix = max(0,(stress-both)/(one-both)) if one>stress else None
    return dict(layer=layer,tokens=tokens,commands=waves,cycles=cycles,reads=reads,
                code_edges=int(live[:,:1024].sum()),scale_edges=int(live[:,1024:].sum()),
                held_ones=int(last.sum()),direct_nJ=direct,private_each_nJ=private,
                direct_trunk_nJ=source['direct'],isolated_trunk_nJ=source['isolated'],
                direct_leak_nJ=fixed,extra_fixed_nJ=overhead,
                direct_wings_nJ=totals['direct'].tolist(),isolated_wings_nJ=totals['isolated'].tolist(),
                stressed_min_single_wing_fraction=mix,extra_stress_nJ=stress,
                upper_leak_and_stalls_min_fraction=upper_mix,masks=masks)


def _refs():
    src = [ROOT/'tools'/n for n in ('isolation_energy.py','shared_power.py','shared_relay.py',
                                    'shared_route.py','shared_pins.py')]
    src += [ROOT/'rtl'/n for n in ('ick_edge_gate.sv','ick_compact_store.sv')]
    return {str(p.relative_to(ROOT)):digest(p) for p in src+[OUT/(n+'.json') for n in REPORTS]}


def analyze(lib,memdir,real):
    refs = _refs()
    power,energy,mapping,fixture = [json.loads((OUT/(n+'.json')).read_text()) for n in REPORTS]
    verify_power(power)
    if digest(real)!=power['fixture_sha256']:
        raise ValueError('expected the same v0.6 fixture')
    target, = [m for m in mapping['cases'] if m['n']==8 and not m['relay']]
    if target['mapped_sha256']!=digest(BUILD/'group8_r0/mapped.json'):
        raise ValueError('projection map differs from evidence')
    pins = loads(lib)
    if len(pins)!=WIDTH:
        raise ValueError('pin width')
    direct, = [d for d in energy['direct'] if d['spacing_um']==528 and d['buffer']=='BUF_X4']
    saved = {}
    with np.load(real,allow_pickle=False) as data:
        for group,trace in zip(fixture['activation_groups'],power['traces'],strict=True):
            i = group['blocks'][0]
            for tokens in TOKENS:
                events = vectors(data['a'][i],data['t'][i],tokens)
                if tokens==32:
                    for e,v in zip(EDGES,events[:2],strict=True):
                        if v.tolist()!=trace['bits']['code'][e]+trace['bits']['scale'][e]:
                            raise ValueError('edge counts differ from RTL')
                saved[trace['layer'],tokens] = events
    src = _checked(lib,LIB_SHA)
    cell = _section(src,'cell','AND2_X4')
    output = _section(cell,'pin','ZN')
    if '(A1 & A2)' not in output:
        raise ValueError('wrong isolation polarity')
    gate = {k:_arc(output,p) for k,p in (('isolated','A1'),('enable','A2'))}
    buffers = load_buffers(lib)
    b,b8 = buffers['BUF_X4'],buffers['BUF_X8']
    leaf = load_leaf(lib)
    tree = topology(8,'shared',spacing_um=528,buffer='BUF_X4')
    cin = dict(direct=b.cin_fF,isolated=_cin(cell,'A1'))
    area = _overhead(src,leaf,b,b8,tree,cell)
    launch,drivers = _sources(src,memdir)
    rc = []
    for factor in (1,2):
        ctrl = _enable(src,leaf,b,b8,_cin(cell,'A2'),factor)
        capacities = {k:sum(e['c_ff']*factor+c for e in tree['root']) for k,c in cin.items()}
        for layout in ('narrow','wide'):
            model = _tree_model(tree,b,gate,ctrl,cin,pins,factor,launch,layout)
            cases = []
            for (layer,tokens),events in saved.items():
                prior = None
                if layout=='narrow' and factor==1 and tokens==32:
                    prior, = [r for r in direct['nominal'] if r['layer']==layer]
                cases.append(_case(events,tokens,layer,model,ctrl,area,pins,factor,prior))
            rc.append(dict(factor=factor,layout=layout,enable=ctrl,timing=model[2],
                           source_cap_fF=capacities,cases=cases))
    return dict(source_sha256=refs,lib_sha256=LIB_SHA,fixture_sha256=power['fixture_sha256'],
                macro_sha256={k:v[1] for k,v in MACROS.items()},clock=clock_probe(src,leaf),
                area=area,drivers=drivers,period_ns=PERIOD_NS,voltage=VOLTAGE,
                wing_terms=['wire','driver_input','projection_input','AND_internal','BUF_internal'],
                rc=rc,includes_projection_logic=False,includes_sram=False,signoff=False)


def verify_isolation(report):
    """Evidence consistency check without the model, synthesis netlist, Liberty or PDK."""
    def check(ok, msg):
        if not ok:
            raise ValueError(msg)
    def same(a,b):
        check(isclose(a,b,abs_tol=1e-9),'energy accounting mismatch')
    power = json.loads((OUT/'shared_power.json').read_text())
    verify_power(power)
    check(report['source_sha256']==_refs() and report['lib_sha256']==LIB_SHA and
          report['macro_sha256']=={k:v[1] for k,v in MACROS.items()} and
          report['fixture_sha256']==power['fixture_sha256'] and not report['signoff'] and
          not report['includes_projection_logic'] and not report['includes_sram'] and
          report['period_ns']==PERIOD_NS and report['voltage']==VOLTAGE, 'stale isolation evidence')
    clk = report['clock']
    same(clk['ck_input_fJ'],clk['pins_fF']['CK']*VOLTAGE**2)
    same(clk['blocked_dynamic_fJ'],clk['ck_input_fJ']+clk['blocked_internal_fJ'])
    same(clk['dff_ck_internal_min_fJ'],min(clk['dff_ck_stable_fJ'].values()))
    check(0<clk['dff_ck_grid_min_fJ']<=clk['dff_ck_internal_min_fJ'] and
          len(clk['constraints_ns'])==9 and len(clk['enabled'])==6 and
          0<clk['constraints_ns']['CK_min_pulse_width_fall']<PERIOD_NS/2,'invalid ICG arcs')
    area = report['area']
    same(area['extra_per_cycle_nJ'],area['extra_leak_nW']*PERIOD_NS*1e-9+
         area['pass_register_clocks_fJ']*1e-6)
    check(area['upper_extra_leak_nW']>=area['extra_leak_nW']>0 and area['extra_area_um2']>0 and
          area['replacement_cells']==2560 and area['enable_buffers']==172,'changed architecture')
    keys = [(f,l) for f in (1,2) for l in ('narrow','wide')]
    check([(r['factor'],r['layout']) for r in report['rc']]==keys,'missing route corner')
    dr = report['drivers']
    for r in report['rc']:
        check(all(0<r['timing'][k]<PERIOD_NS for k in ('direct','isolated','enable')) and
              0<r['timing']['max_leaf_slew_ns']<.198535,'bad RC probe')
        for cap in r['source_cap_fF'].values():
            check(cap<dr['mux_new_max_fF'] and (cap<dr['mux_old_max_fF'])==(r['factor']==1),
                  'MUX output capacity')
        check([(c['layer'],c['tokens']) for c in r['cases']]==
              [(l,t) for l in (0,17) for t in TOKENS],'missing activity cases')
        for c in r['cases']:
            w = (c['tokens']+7)//8
            check(c['commands']==w and c['cycles']==w*4379 and c['reads']==w*4096,
                  'bad command accounting')
            same(c['direct_leak_nJ'],area['direct_per_cycle_nJ']*c['cycles'])
            same(c['extra_fixed_nJ'],area['extra_per_cycle_nJ']*c['cycles'])
            same(c['direct_nJ'],c['direct_trunk_nJ']+c['direct_leak_nJ']+
                 sum(sum(terms) for terms in c['direct_wings_nJ']))
            masks = c['masks']
            check(set(masks)=={f'{a:02x}>{b:02x}' for a,b in MASKS},'missing masks')
            for old,new in MASKS:
                m = masks[f'{old:02x}>{new:02x}']
                extra = m['switch_nJ']
                check((extra>0 if wings(old)!=wings(new) else extra==0),'incorrect enable event')
                on = wings(new)
                terms = c['isolated_wings_nJ']
                same(m['isolated_nJ'],extra+c['isolated_trunk_nJ']+c['direct_leak_nJ']+
                     c['extra_fixed_nJ']+sum(sum(terms[i]) for i in (0,1) if on[i]))
                same(m['saving_nJ'],c['direct_nJ']-m['isolated_nJ'])
                same(m['saving_high_hidden_nJ'],m['saving_nJ']-
                     sum(terms[i][AND] for i in (0,1) if not on[i]))
                k = new.bit_count()
                same(m['avoided_reads'],c['reads']*(k-1))
                if k==1:
                    check(m['threshold_pJ'] is None,'single active cluster has no avoided read')
                else:
                    same(m['threshold_pJ']*m['avoided_reads']*.001,
                         m['isolated_nJ']-k*c['private_each_nJ'])
            both = masks['ff>ff']['saving_nJ']
            single = min(masks[k]['saving_high_hidden_nJ'] for k in ('0f>f0','f0>0f'))
            single -= max(masks[k]['switch_nJ'] for k in ('0f>ff','ff>0f'))
            same(both+(single-both)*c['stressed_min_single_wing_fraction'],0.)
            same(both+(single-both)*c['upper_leak_and_stalls_min_fraction'],c['extra_stress_nJ'])
            check(0<c['stressed_min_single_wing_fraction']<=c['upper_leak_and_stalls_min_fraction']<1,
                  'bad duty fraction')
    return True


if __name__=='__main__':
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--lib',type=Path,default=LIB)
    parser.add_argument('--memdir',type=Path,default=MEMDIR)
    parser.add_argument('--real',type=Path,default=FIXTURE)
    parser.add_argument('--verify',action='store_true')
    args = parser.parse_args()
    target = OUT/'isolation_energy.json'
    data = json.loads(target.read_text()) if args.verify else analyze(args.lib,args.memdir,args.real)
    verify_isolation(data)
    if not args.verify:
        write(target,data)
    print('Verified conditional broadcast, 2 layouts × 2 RC corners × 10 traces × 10 mask pairs')
