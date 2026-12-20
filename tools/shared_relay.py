"""Energy sensitivity of the clock-enable receiver on a single 1280-bit shared A port."""
from argparse import ArgumentParser
from collections import Counter,defaultdict
from functools import lru_cache
import json
from math import isclose
from pathlib import Path
import re
from .shared_common import BUILD,OUT,ROOT,digest,write,rtl_id
from .shared_pins import loads
from .shared_power import (LIB,LIB_SHA,PERIOD_NS,VOLTAGE,_checked,_coord,_numbers,_section,
                           load_buffers,load_leaf,verify_power)

WIDTH = 1280
EXEC = 1+4*4123
LOAD = 1024
R0,R1 = (BUILD/f'group8_r{i}/mapped.json' for i in (0,1))
MAPPING = OUT/'shared_map.json'
POWER = OUT/'shared_power.json'


def _architecture(lane):
    """Check feedback polarity, QN, clock and every endpoint in the enable tree."""
    ff, mux, buf = {},{},{}
    fan=defaultdict(list)
    ck, = lane['ports']['clk']['bits']
    for cell in lane['cells'].values():
        name=cell['type']
        current=cell['connections']
        if name=='DFF_X1':
            ff[current['D'][0]]=current
        elif name=='MUX2_X1':
            mux[current['B'][0]]=current
        elif name=='BUF_X1':
            buf[current['Z'][0]]=current['A'][0]
        for pin,bits in current.items():
            if pin in ('Q','QN','Z','ZN') or cell.get('port_directions',{}).get(pin)=='output':
                continue
            for bit in bits:
                fan[bit].append((name,pin))
    bus=lane['ports']['bus']['bits']
    if len(bus)!=WIDTH or len(mux)!=WIDTH or len(ff)!=WIDTH:
        raise ValueError('incorrect relay width')
    start, = lane['ports']['advance']['bits']
    tree=defaultdict(set)
    nsel=Counter()
    for i,bit in enumerate(bus):
        m=mux[bit]
        d,=m['Z']
        f=ff[d]
        q,=f['Q']
        target='acts' if i<1024 else 'act_scales'
        if (f['CK']!=[ck] or m['A']!=[q] or fan[bit]!=[('MUX2_X1','B')]
                or fan[f['QN'][0]] or fan[d]!=[('DFF_X1','D')]
                or sorted(fan[q])!=[('MUX2_X1','A'),('ick_projection',target)]):
            raise ValueError('changed relay feedback, clock or active pin loads')
        s,=m['S']
        nsel[s]+=1
        visited=set()
        while s!=start:
            if s in visited:
                raise ValueError('cyclic relay control')
            visited.add(s)
            tree[buf[s]].add(s)
            s=buf[s]
    def describe(node):
        if len(fan[node])!=nsel[node]+len(tree[node]):
            raise ValueError('unexpected relay select load')
        return nsel[node], [describe(branch) for branch in sorted(tree[node])]
    return describe(start)


def _groups(pin,key):
    out={}
    for sub in re.split(r'\b'+key+r'\s*\(\s*\)\s*{',pin)[1:]:
        when=re.search(r'when\s*:\s*"([^"]+)"',sub)
        related=re.search(r'related_pin\s*:\s*"([^"]+)"',sub)
        idx=(related[1] if related else '',when[1] if when else '')
        if idx in out:
            raise ValueError('ambiguous Liberty power arc')
        out[idx]=sub
    return out


def _table(group,key):
    section=_section(group,key,'(?:Hidden_power_7|Power_7_7|Timing_7_7|scalar)')
    values=_numbers(section,'values')
    if len(values)==1:
        return lambda slew,load=0: values[0]
    axis=_numbers(section,'index_1')
    cap=_numbers(section,'index_2') if 'index_2' in section else ()
    if len(values)!=len(axis)*max(1,len(cap)):
        raise ValueError('bad energy table')
    def lookup(slew,load=0):
        i,x=_coord(axis,slew)
        if not cap:
            return (1-x)*values[i]+x*values[i+1]
        j,y=_coord(cap,load)
        p=len(cap)
        base=i*p+j
        return ((1-x)*((1-y)*values[base]+y*values[base+1])+
                x*((1-y)*values[base+p]+y*values[base+p+1]))
    return lookup


def _tables(lib):
    text=_checked(lib,LIB_SHA)
    dff=_section(text,'cell','DFF_X1')
    mux=_section(_section(text,'cell','MUX2_X1'),'pin','Z')
    out={}
    for pin in ('D','CK','Q','QN','Z'):
        block=mux if pin=='Z' else _section(dff,'pin',pin)
        for (rel,when),group in _groups(block,'internal_power').items():
            for edge in ('rise','fall'):
                out[pin,rel,when,edge]=_table(group,edge+'_power')
    for (rel,when),group in _groups(mux.split('internal_power')[0],'timing').items():
        for edge in ('rise','fall'):
            out['slew',rel,when,edge]=_table(group,edge+'_transition')
    return out


def _control(tree,b,leaf,slew):
    # Root input and all descendant pin caps exactly once; same source
    # remains asserted for the entire unblocked command, one up/down pair.
    def branch(node,edge,s):
        nsel,children=node
        cap=nsel*leaf['mux_S_fF']+len(children)*b.cin_fF
        _,new,internal=b.lookup(s,cap,edge)
        pairs=[branch(child,edge,new) for child in children]
        return (1+sum(n for n,_,_ in pairs),internal+sum(e for _,e,_ in pairs),
                cap+sum(c for _,_,c in pairs))
    nsel,children=tree
    charge=(nsel*leaf['mux_S_fF']+len(children)*b.cin_fF)*VOLTAGE**2
    for edge in ('rise','fall'):
        values=[branch(c,edge,slew) for c in children]
        nbuf=sum(n for n,_,_ in values)
        charge+=sum(i+0.5*c*VOLTAGE**2 for _,i,c in values)
    return nbuf,charge


def _sample(lut,tree,b,leaf,caps,r,*,ck=.05,data=.05,late=False,qn=True,stub=0.,bias=0.5,
            previous_feedback=False):
    nbuf,select=_control(tree,b,leaf,ck)
    leaks=(leaf['dff_leak_nW']+leaf['mux_leak_nW'])*WIDTH+nbuf*b.leak_nW
    # For each CK rise and each CK fall first use the matched (D=Q)
    # estimate. Replace only mismatched half-cycles by the actual event.
    steady={}
    for edge in ('rise','fall'):
        steady[edge]=sum(frac*lut['CK','',condition,edge](ck)
                         for frac,condition in ((1-bias,'!D & !Q & QN'),(bias,'D & Q & !QN')))
    still_clock=sum(steady.values())*WIDTH
    ck_pin=(leaf['dff_CK_fF']+stub)*VOLTAGE**2*WIDTH
    idle_cycle_nJ=(still_clock+ck_pin)*1e-6+leaks*PERIOD_NS*1e-9
    terms=Counter(ck_internal_fJ=still_clock*EXEC,ck_pin_fJ=ck_pin*EXEC,
                  select_tree_fJ=select,leakage_fJ=leaks*EXEC*PERIOD_NS*1e-3)
    events=0
    d_load=leaf['dff_D_fF']+stub
    feedback=leaf['mux_A_fF']+stub
    for edge,opp,condition,qstate,other in (
            ('rise','fall','D & !Q & QN','!Q & QN','!A & S'),
            ('fall','rise','!D & Q & !QN','Q & !QN','A & S')):
        per_bit=r['bits']['code'][edge]+r['bits']['scale'][edge]
        if len(per_bit)!=WIDTH:
            raise ValueError('wrong activity vector')
        count=sum(per_bit)
        events+=count
        # If the incoming bit arrives before Q feedback settles, sample
        # the alternate valid sensitization arc as a sensitivity.
        if previous_feedback:
            other='A & S' if edge=='rise' else '!A & S'
        d_slew=lut['slew','B',other,edge](data,d_load)
        ck_replace=lut['CK','',condition,'rise'](ck)-steady['rise']
        if not late:
            ck_replace+=lut['CK','',condition,'fall'](ck)-steady['fall']
        terms['ck_internal_fJ']+=count*ck_replace
        terms['mux_internal_fJ']+=count*lut['Z','B',other,edge](data,d_load)
        terms['d_internal_fJ']+=count*lut['D','',('!CK' if late else 'CK')+' & '+qstate,edge](d_slew)
        terms['d_pin_fJ']+=count*0.5*d_load*VOLTAGE**2
        terms['q_feedback_fJ']+=count*0.5*feedback*VOLTAGE**2
        terms['q_internal_fJ']+=sum(t*lut['Q','CK','',edge](ck,c+feedback)
                                    for t,c in zip(per_bit,caps,strict=True))
        # QN is electrically open in the mapped module. No external QN
        # switching charge. Its smallest tabulated load is a proxy only.
        terms['qn_internal_fJ']+=count*lut['QN','CK','',opp](ck,0.365616) if qn else 0.
    if events>WIDTH*EXEC or terms['ck_internal_fJ']<0:
        raise ValueError('invalid CK event partition')
    active=sum(terms.values())*1e-6
    return dict(command_nJ=active,load_nJ=LOAD*idle_cycle_nJ,relay_nJ=active+LOAD*idle_cycle_nJ,
                per_extra_idle_cycle_nJ=idle_cycle_nJ,command_terms_fJ=dict(terms),
                events=events,select_buffers=nbuf)


VARIANTS={'late_data':dict(late=True),'qn_omitted':dict(qn=False),
          'feedback_opposite':dict(previous_feedback=True),
          'early_fast':dict(ck=.02,data=.01),'late_slow':dict(ck=.1,data=.15,late=True),
          'low_state_bias':dict(bias=0.),'high_state_bias':dict(bias=1.),
          'one_fF_each_ck_d_q':dict(stub=1.)}


def _source():
    return {str(p.relative_to(ROOT)):digest(p) for p in
            (Path(__file__).resolve(),ROOT/'tools/shared_pins.py',MAPPING,POWER)}


def verify_relay(report,power):
    if (report['source_sha256']!=_source() or report['lib_sha256']!=LIB_SHA or
            report['rtl_sha256']!=rtl_id() or report['load_cycles']!=LOAD or
            report['command_cycles']!=EXEC or report['measured_on_silicon'] or
            report['bus_bits']!=WIDTH or report['scenarios']!=VARIANTS):
        raise ValueError('stale relay evidence')
    for t,r in zip(report['traces'],power['traces'],strict=True):
        expected=sum(sum(v.values()) for v in r['read_edges'].values())
        if (t['events']!=expected or t['layer']!=r['layer'] or
                t['per_extra_idle_cycle_nJ']!=report['per_extra_idle_cycle_nJ'] or
                t['select_buffers']!=143 or
                not isclose(t['load_nJ'],LOAD*t['per_extra_idle_cycle_nJ']) or
                not isclose(t['command_nJ'],sum(t['command_terms_fJ'].values())*1e-6) or
                not isclose(t['relay_nJ'],t['load_nJ']+t['command_nJ']) or
                set(t['sensitivities'])!=set(VARIANTS)):
            raise ValueError('relay energy mismatch')
    return True


def report(lib):
    power=json.loads(POWER.read_text())
    verify_power(power)
    source=_source()
    mapping=json.loads(MAPPING.read_text())
    if mapping['rtl_sha256']!=rtl_id() or mapping['lib_sha256']!=LIB_SHA:
        raise ValueError('stale mapping')
    for flag,path in enumerate((R0,R1)):
        row,=[r for r in mapping['cases'] if r['n']==8 and r['relay']==bool(flag)]
        if digest(path)!=row['mapped_sha256']:
            raise ValueError('mapped netlist changed')
    lanes=json.loads(R1.read_text())['modules']
    lane,=[v for k,v in lanes.items() if 'ick_shared_lane' in k]
    tree=_architecture(lane)
    caps=loads(lib)
    lut=_tables(lib)
    buf=load_buffers(lib)['BUF_X1']
    leaf=load_leaf(lib)
    traces=[]
    for r in power['traces']:
        args=(lut,tree,buf,leaf,caps,r)
        base=_sample(*args)
        sensitivity={key:_sample(*args,**kw)['relay_nJ'] for key,kw in VARIANTS.items()}
        traces.append(dict(layer=r['layer'],**base,sensitivities=sensitivity))
    out=dict(source_sha256=source,lib_sha256=LIB_SHA,rtl_sha256=rtl_id(),command_cycles=EXEC,
             load_cycles=LOAD,bus_bits=WIDTH,period_ns=PERIOD_NS,volt_V=VOLTAGE,clock_slew_ns=.05,
             data_slew_ns=.05,projection_pin_range_fF=[min(caps),max(caps)],scenarios=VARIANTS,
             per_extra_idle_cycle_nJ=traces[0]['per_extra_idle_cycle_nJ'],traces=traces,
             measured_on_silicon=False,includes_upstream_mux_B_cap=False,includes_projection_pin_charge=False)
    verify_relay(out,power)
    return out


if __name__=='__main__':
    ap=ArgumentParser(description=__doc__)
    ap.add_argument('--lib',type=Path,default=LIB)
    result=report(ap.parse_args().lib)
    write(OUT/'shared_relay.json',result)
    for t in result['traces']:
        print(t['layer'],t['relay_nJ'],t['per_extra_idle_cycle_nJ'],t['sensitivities'])
