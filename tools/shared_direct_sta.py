"""Trace the actual 4-token W6 dot-product cone behind an eight-way unregistered A bus."""
from argparse import ArgumentParser
from collections import Counter,defaultdict
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import resource
import subprocess
from .shared_common import ROOT,BUILD,OUT,digest,write,rtl_id
from .array_map import MACROS
from .array_sta import load_limits
from .shared_power import LIB,MEMDIR,load_buffers
from .shared_route import assign
from .shared_pins import loads
from .projection_synth import LIB_SHA

D=BUILD/'physical/direct'
RAM='fakeram45_1024x32'
SIZE=512
TCL="""read_liberty $::env(ICK_LIB)
read_liberty $::env(ICK_MEM)
read_verilog direct.v
link_design direct
create_clock -name core -period 4 [get_ports clk]
set_clock_uncertainty -setup 0.100 [get_clocks core]
set_clock_uncertainty -hold 0.030 [get_clocks core]
read_spef direct.spef
set launches [get_pins ram*/clk]
set ends [get_pins target*/D]
puts "PINS [llength $launches] [llength $ends]"
foreach mode {max min} {
  puts "BEGIN $mode"
  report_checks -path_delay $mode -from $launches -to $ends -group_count 1 -fields {capacitance slew} -digits 7
  report_checks -path_delay $mode -from $launches -to $ends -group_count 2100 -endpoint_count 1 -format summary -digits 7 -no_line_splits
  puts "END $mode"
}
set corner [sta::cmd_corner]
foreach pin [get_pins {buf*/Z ram*/rd_out*}] {
  set net [$pin net]
  set name [get_full_name $net]
  if {![regexp {^w[0-9]+_} $name]} {continue}
  set cap [expr {max([$net capacitance rise $corner max],[$net capacitance fall $corner max])}]
  set vertex [lindex [$pin vertices] 0]
  set slew [expr {max([lindex [$vertex slews rise] 1],[lindex [$vertex slews fall] 1])*1e9}]
  puts "LOAD $name [sta::capacitance_sta_ui $cap] $slew"
}
foreach pin [sta::pin_slew_limit_violations NULL max] {
  puts "VIOL [get_full_name $pin]"
}
if {$::env(ICK_INTERNAL)} {
    set total 0
    foreach pin [get_pins -quiet {u*/Z u*/ZN u*/Q u*/QN target*/Q target*/QN}] {
        set net [$pin net]
        if {$net=="NULL"} {error "floating net"}
        set cap [expr {max([$net capacitance rise $corner max],[$net capacitance fall $corner max])}]
        set pinname [get_full_name $pin]
        set key [get_property [$pin instance] ref_name]/[lindex [split $pinname /] end]
        if {![info exists peak($key)] || $peak($key)<$cap} {
            set peak($key) $cap
            set bestpin($key) $pinname
        }
        if {$cap>10e-15} {
            puts "BIG $key $pinname [sta::capacitance_sta_ui $cap]"
        }
        incr total
    }
    foreach key [lsort [array names peak]] {
        puts "LOCAL $key $bestpin($key) [sta::capacitance_sta_ui $peak($key)]"
    }
    puts "LOCAL_COUNT $total"
}
puts "DONE"
"""


def inputs():
    src=BUILD/'group8_r0'
    report=json.loads((OUT/'shared_map.json').read_text())
    mapped,=[c for c in report['cases'] if c['n']==8 and not c['relay']]
    if (report['rtl_sha256']!=rtl_id() or mapped['netlist_sha256']!=digest(src/'netlist.v')
            or mapped['mapped_sha256']!=digest(src/'mapped.json')):
        raise ValueError('stale shared-map input')
    mods=json.loads((src/'mapped.json').read_text())['modules']
    def find(name):
        result,=[v for k,v in mods.items() if name in k]
        return result
    for parent,pin,child,child_pin,count in [('ick_shared_lane','bus','ick_projection','acts',2),
            ('ick_projection','acts','pe04','acts',1),('pe04','acts','w4a8_group','acts',1),
            ('w4a8_group','acts','booth6_lane','a',64)]:
        root=find(parent)
        targets=[c['connections'][child_pin] for c in root['cells'].values() if child in c['type']]
        port=root['ports'][pin]['bits']
        if len(targets)!=count or sorted(targets,key=lambda x:port.index(x[0]))!=[
                port[i:i+len(targets[0])] for i in range(0,count*len(targets[0]),len(targets[0]))]:
            raise ValueError('unexpected alias or intermediate cell')
    return find('w4a8_group'),find('booth6_lane'),mapped


def mapped_logic(group,booth,tree):
    """Expand just the combinational Booth instances. Keep every mapped group cell."""
    pins=defaultdict(list)
    names=Counter()
    lines=[]
    acc=set()
    for i in range(4):
        acc.update(group['netnames'][f'req[{i}].acc']['bits'])
    partial=set(group['ports']['partials']['bits'])
    if len(acc)!=128 or len(partial)!=128:
        raise ValueError('lost accumulators')
    inputs=['clk']
    root_target={e['dst']:node for node,edges in tree.items() for e in edges}
    for unit in range(8):
        local={}
        for p,port in group['ports'].items():
            if port['direction']!='input':
                continue
            for i,b in enumerate(port['bits']):
                if p=='acts':
                    local[b]=f'w{i}_'+root_target['q'+str(unit)]
                elif p=='clk':
                    local[b]='clk'
                else:
                    local[b]=f'i{unit}_{p}_{i}'
                    inputs.append(local[b])
        acts={b:i for i,b in enumerate(group['ports']['acts']['bits'])}
        n=0
        def visit(module,prefix,known,lanes):
            nonlocal n
            def wire(b):
                if isinstance(b,str):
                    if b not in ('0','1'):
                        raise ValueError('undriven bit')
                    return "1'b"+b
                return known.get(b,f'{prefix}_{b}')
            for cell in module['cells'].values():
                con=cell['connections']
                typ=cell['type']
                if typ=='booth6_lane':
                    port_map={b:x for port,port_info in booth['ports'].items()
                              for b,x in zip(port_info['bits'],con[port],strict=True)}
                    idx=lanes[con['a'][0]]
                    visit(booth,f'u{unit}_mul{idx}',{b:wire(x) for b,x in port_map.items()},
                          {b:lanes[x] for b,x in port_map.items() if x in lanes})
                    continue
                name=f'u{unit}_{n}'
                if typ=='DFF_X1' and (con['Q'][0] in acc or con['Q'][0] in partial):
                    name='target'+('a' if con['Q'][0] in acc else 'p')+name
                n+=1
                names[typ]+=1
                terms=[]
                for pin,bits in con.items():
                    b,=bits
                    terms.append(f'.{pin}({wire(b)})')
                    if b in lanes:
                        pins[unit,lanes[b]].append(name+':'+pin)
                lines.append(f'{typ} {name} ('+','.join(terms)+');')
        visit(group,f'u{unit}',local,acts)
    reference=Counter(c['type'] for c in group['cells'].values())
    count=reference.pop('booth6_lane')
    reference.update({k:count*v for k,v in Counter(c['type'] for c in booth['cells'].values()).items()})
    if names!={k:v*8 for k,v in reference.items()} or len(pins)!=8*SIZE:
        raise ValueError('mapped cell count mismatch')
    ports=','.join(inputs)
    return ['module direct('+ports+');','input '+ports+';']+lines,pins,names


def compose(logic,tree,bufname,scale,kind):
    lines,pins,_=logic
    v=[]
    s=['*SPEF "IEEE 1481-1998"','*DESIGN "direct"','*DATE "2026-12-20"','*VENDOR "ick"',
       '*PROGRAM "shared_direct_sta"','*VERSION "1"','*DESIGN_FLOW "PIN_CAP NONE"',
       '*DIVIDER /','*DELIMITER :','*BUS_DELIMITER [ ]','*T_UNIT 1 NS','*C_UNIT 1 FF',
       '*R_UNIT 1 OHM','*L_UNIT 1 HENRY']
    if kind=='scale':
        outputs=','.join(f'w{i}_root' for i in range(127,-1,-1))
        v.append(f'wire [255:128] unused; fakeram45_128x256 ram0 (.clk(clk),.rd_out({{unused,{outputs}}}));')
    for j in range(SIZE//32 if kind=='code' else 0):
        outputs=','.join(f'w{i}_root' for i in range(32*j+31,32*j-1,-1))
        v.append(f'{RAM} ram{j} (.clk(clk),.rd_out({{{outputs}}}));')
    for i in range(SIZE if kind=='code' else 128):
        for parent,edges in tree.items():
            net=f'w{i}_{parent}'
            driver=f'ram{i//32}:rd_out[{i%32}]' if kind=='code' else f'ram0:rd_out[{i}]'
            if parent!='root':
                driver=f'buf{i}_{parent}:Z'
            total=scale*sum(e['c_ff'] for e in edges)
            s.extend([f'*D_NET {net} {total}','*CONN',f'*I {driver} O'])
            caps=[(driver,total/2)]
            resist=[]
            for e in edges:
                name=e['dst']
                if name.startswith('b'):
                    v.append(f'{bufname} buf{i}_{name} (.A({net}),.Z(w{i}_{name}));')
                    receivers=[f'buf{i}_{name}:A']
                else:
                    receivers=pins[int(name[1:]),i]
                s.extend(f'*I {pin} I' for pin in receivers)
                caps.append((receivers[0],scale*e['c_ff']/2))
                resist.append((driver,receivers[0],scale*e['r_ohm']))
                resist.extend((receivers[0],pin,.001) for pin in receivers[1:])
            s.append('*CAP')
            s.extend(f'{j} {pin} {c}' for j,(pin,c) in enumerate(caps,1))
            s.append('*RES')
            s.extend(f'{j} {a} {b} {r}' for j,(a,b,r) in enumerate(resist,1))
            s.append('*END')
    return '\n'.join(lines+v+['endmodule','']), '\n'.join(s+[''])


def limit():
    resource.setrlimit(resource.RLIMIT_AS,(3500*1024**2,3500*1024**2))


def trial(group,booth,spacing,bufname,scale,lib,memdir,local=False,kind="code",repair=None):
    tree=assign(8,'shared',buffer=bufname,spacing_um=spacing)['per_source_bit']
    logic=mapped_logic(group,booth,tree) if kind=='code' else scale_logic(group,tree)
    v,s=compose(logic,tree,bufname,scale,kind)
    if repair:
        v=resize(v,repair)
    path=D/f'{kind}_{bufname}_{spacing}_{scale}'
    if repair:
        path=path.with_name(path.name+'_repair')
    path.mkdir(parents=True,exist_ok=True)
    for name,content in [('direct.v',v),('direct.spef',s),('run.tcl',TCL)]:
        (path/name).write_text(content)
    env=dict(os.environ,ICK_INTERNAL=str(int(local)),ICK_LIB=str(lib),ICK_MEM=str(memdir/((RAM if kind=='code' else 'fakeram45_128x256')+'.lib')))
    with (path/'sta.log').open('w') as f:
        run=subprocess.run(['sta','-no_init','-no_splash','-exit','run.tcl'],env=env,cwd=path,
             text=True,stdout=f,stderr=subprocess.STDOUT,timeout=150,preexec_fn=limit)
    run.check_returncode()
    return path,tree,logic[2]


def scale_logic(proj,tree):
    """Forward closure of all scale bits until the first FF. Expose cut inputs."""
    scale=proj['ports']['act_scales']['bits']
    live=set(scale)
    while True:
        size=len(live)
        for c in proj['cells'].values():
            if c['type'] in ('DFF_X1','pe04','ick_reduce'):
                continue
            signals=c['connections']
            if any(k not in ('Z','ZN') and live.intersection(v) for k,v in signals.items()):
                out,=[signals[k][0] for k in ('Z','ZN') if k in signals]
                live.add(out)
        if len(live)==size:
            break
    ff=[]
    cells=[]
    driven=set()
    used=set()
    for c in proj['cells'].values():
        con=c['connections']
        if not any(live.intersection(v) for v in con.values()):
            continue
        if c['type'] in ('pe04','ick_reduce'):
            raise ValueError('unexpected scale terminal outside projection')
        if c['type']=='DFF_X1':
            if con['D'][0] not in live:
                continue
            ff.append(con['Q'][0])
        for pin,values in con.items():
            (driven if pin in ('Z','ZN','Q','QN') else used).update(values)
        cells.append(c)
    sa=set(proj['netnames']['sa']['bits'])
    if len(ff)!=192 or len(sa)!=128 or not sa<=set(ff):
        raise ValueError('scale endpoint mismatch')
    cuts=used-driven-set(scale)-set(proj['ports']['clk']['bits'])
    source={e['dst']:node for node,edges in tree.items() for e in edges}
    bits={b:i for i,b in enumerate(scale)}
    pins=defaultdict(list)
    names=Counter()
    inputs=['clk']
    lines=[]
    for unit in range(8):
        def wire(b):
            if b==proj['ports']['clk']['bits'][0]:
                return 'clk'
            if b in bits:
                return f'w{bits[b]}_'+source['q'+str(unit)]
            if isinstance(b,str):
                if b not in ('0','1'):
                    raise ValueError('bad cut')
                return "1'b"+b
            return f'x{unit}_{b}'
        inputs.extend(wire(b) for b in sorted(cuts) if not isinstance(b,str))
        for j,c in enumerate(cells):
            name=f'u{unit}_{j}'
            if c['type']=='DFF_X1':
                name=('targets' if c['connections']['Q'][0] in sa else 'targetc')+name
            names[c['type']]+=1
            terms=[]
            for pin,val in c['connections'].items():
                b,=val
                if b in bits:
                    pins[unit,bits[b]].append(name+':'+pin)
                terms.append(f'.{pin}({wire(b)})')
            lines.append(f'{c["type"]} {name} ('+','.join(terms)+');')
    if len(pins)!=8*128:
        raise ValueError('scale input coverage')
    ports=','.join(inputs)
    return ['module direct('+ports+');','input '+ports+';']+lines,pins,names


def load_violations(text,limits):
    bad={}
    for line in text.splitlines():
        if not line.startswith('BIG '):
            continue
        _,family,name,cap=line.split()
        if float(cap)>limits[tuple(family.split('/'))]:
            bad[name.split('/')[0]]=family.split('/')[0]
    return bad


def resize(v,repair):
    """Delay-neutral net connectivity; only change drive strength on overloaded gates."""
    seen=set()
    def substitute(m):
        cell,name=m.groups()
        if name not in repair:
            return m[0]
        if cell!=repair[name] or name in seen:
            raise ValueError('driver mismatch')
        seen.add(name)
        return cell[:-1]+'2 '+name+' ('
    upgraded=re.sub(r'(?m)^(NOR[34]_X1) (u\d+_\d+) \(',substitute,v)
    if seen!=repair.keys():
        raise ValueError('unexpected repair list')
    return upgraded


BASE=[('BUF_X4',528,1),('BUF_X4',528,2),('BUF_X2',320,1),('BUF_X2',320,2),('BUF_X8',528,2)]
FIXED=[('BUF_X4',528,2),('BUF_X2',320,2),('BUF_X4',528,1)]


def local_check(log,limits):
    """All pin-class maxima must be available; list exact IDs over the limits."""
    bad=load_violations(log,limits)
    classes={}
    for line in log.splitlines():
        if line.startswith('LOCAL '):
            _,key,name,actual=line.split()
            limit=limits[tuple(key.split('/'))]
            if float(actual)>limit:
                if limit<10 or name.split('/')[0] not in bad:
                    raise ValueError('incomplete local inspection')
                classes[key]=dict(max_ff=float(actual),limit_ff=limit)
    if set(k.split('/')[0] for k in classes)!=set(bad.values()):
        raise ValueError('local violation classes')
    total=int(re.search(r'^LOCAL_COUNT (\d+)',log,re.M)[1])
    return dict(checked_outputs=total,overloaded_by_cell=dict(sorted(Counter(bad.values()).items())),
                peak_excess=classes)


def liberty_capacities(lib):
    result={}
    for block in re.split(r'(?m)^\s*cell\s*\(',lib.read_text())[1:]:
        name=block.split(')')[0].strip()
        for pin in re.split(r'(?m)^\s*pin\s*\(',block)[1:]:
            label=pin.split(')')[0].strip()
            values={k:float(x) for k,x in re.findall(
                r'(?m)^\s*((?:rise_|fall_)?capacitance)\s*:\s*([0-9.]+)',pin)}
            if 'capacitance' in values:
                result[name,label]=tuple(values.get(direction+'_capacitance',values['capacitance'])
                                         for direction in ('rise','fall'))
    return result


def net_caps(netlist,capacitances):
    totals=defaultdict(lambda:[0.,0.])
    for line in netlist.splitlines():
        if '(w' not in line or ' ram' in line:
            continue
        cell=line.split()[0]
        for pin,net in re.findall(r'\.(\w+)\((w\d+_\w+)\)',line):
            if pin=='Z':
                continue
            for i,c in enumerate(capacitances[cell,pin]):
                totals[net][i]+=c
    return {k:max(v) for k,v in totals.items()}


def analyze(path,kind,tree,buf,loads_per_pin,scale,limits,capacitances):
    log=(path/'sta.log').read_text()
    if not log.strip().endswith('DONE') or re.search(r'^(Warning:|Error:)',log,re.M):
        raise ValueError('unexpected STA diagnostics for '+str(path))
    code=kind=='code'
    groups={'a':128,'p':128} if code else {'s':128,'c':64}
    pins=512 if code else 128
    expected=2048 if code else 1536
    if f'PINS {16 if code else 1} {expected}\n' not in log:
        raise ValueError('bad endpoint count')
    out=dict(kind=kind,endpoints=expected,netlist_sha256=digest(path/'direct.v'),
             spef_sha256=digest(path/'direct.spef'))
    for mode,name in [('max','setup'),('min','hold')]:
        part=log.split('BEGIN '+mode+'\n')[1].split('END '+mode)[0]
        hits=re.findall(r'(?m)^ram\d+/rd_out\[\d+\]\s+\(\S+\)\s+(target([apsc])u(\d+)_\d+)/D\s+'
                        r'\(DFF_X1\)\s+([-\d.]+)\s*$',part)
        if (len(hits)!=expected or len({row[0] for row in hits})!=expected or
                Counter((t,int(unit)) for _,t,unit,_ in hits)!={(t,i):x for t,x in groups.items() for i in range(8)}):
            raise ValueError('incomplete or unrelated endpoint paths')
        slacks=[float(row[-1]) for row in hits]
        worst=min(slacks)
        if abs(worst-float(re.search(r'([-\d.]+)\s+slack \(',part)[1]))>1e-5:
            raise ValueError('inconsistent summary')
        out[name+'_ns']=worst
        out[name+'_violations']=sum(v<0 for v in slacks)
        out[name+'_by_group_ns']={key:min(float(r[-1]) for r in hits if r[1]==key) for key in groups}
        out[mode+'_arrival_ns']=float(re.search(r'([-\d.]+)\s+data arrival time',part)[1])
    caps=re.findall(r'(?m)^LOAD w(\d+)_(\w+) (\S+) (\S+)$',log)
    if (len(caps)!=pins*len(tree) or len({(i,n) for i,n,_,_ in caps})!=len(caps)):
        raise ValueError('incorrect net count')
    over=0
    sink_caps=net_caps((path/'direct.v').read_text(),capacitances)
    for idx,node,actual,slew in caps:
        i=int(idx)
        if i>=pins:
            raise ValueError('bad net index')
        # The maximum of the two *summed* rise/fall caps can be less than
        # summing the maximum of every pin. Independently check both bounds.
        upper=sum(buf.cin_fF if e['dst'].startswith('b') else
                  loads_per_pin[i if code else 1024+i] for e in tree[node])
        receivers=sink_caps[f'w{i}_{node}']
        if not -1e-5<=upper-receivers<=.002:
            raise ValueError('mapped fanout inconsistent with netlist')
        expected=sum(scale*e['c_ff'] for e in tree[node])+receivers
        if abs(float(actual)-expected)>1e-3:
            raise ValueError(f'inconsistent SPEF cap {idx} {node} {actual} {expected}')
        if node=='root' and float(slew)>.227:
            raise ValueError('SRAM slew')
        over+=float(actual)>(500 if node=='root' else buf.max_load_fF)
    out.update(annotated_nets=len(caps),peak_wire_load_including_sinks_ff=max(float(v[2]) for v in caps),
               broadcast_load_violations=over,slew_violations=log.count('\nVIOL '))
    if 'LOCAL_COUNT' in log:
        out['local']=local_check(log,limits)
    return out


def repair_summary(repair,lib):
    from .shared_map import cell_areas
    areas=cell_areas(lib)
    text=lib.read_text()
    diff=0
    for orig,count in Counter(repair.values()).items():
        new=orig[:-1]+'2'
        def truth(cell):
            block=text.split(f'cell ({cell}) {{')[1].split('cell (')[0]
            return re.search(r'function\s*:\s*"([^"]+)"',block)[1]
        if truth(orig)!=truth(new):
            raise ValueError('function changed')
        diff+=count*(areas[new]-areas[orig])
    return dict(changed_cells_one_half=len(repair),extra_area_one_half_um2=round(diff,5),
                extra_area_both_halves_um2=round(2*diff,5),verified_matching_functions=True,
                repair_list_sha256=sha256(json.dumps(repair,sort_keys=True).encode()).hexdigest())


def report(lib,memdir,*,rerun=True):
    if digest(lib)!=LIB_SHA or any(digest(memdir/(n+'.lib'))!=MACROS[n][1] for n in (RAM,'fakeram45_128x256')):
        raise ValueError('library mismatch')
    group,booth,mapped=inputs()
    proj=json.loads((BUILD/'group8_r0/mapped.json').read_text())['modules']['ick_projection']
    buffers=load_buffers(lib)
    limits=load_limits([lib])
    capacitance=loads(lib)
    cap_by_direction=liberty_capacities(lib)
    cases=[]
    repair={}
    for kind,fixed,variants in [('code',False,BASE),('scale',False,BASE),('code',True,FIXED)]:
        source=group if kind=='code' else proj
        for i,(name,spacing,factor) in enumerate(variants):
            local=fixed or i==0
            if rerun:
                path,tree,_=trial(source,booth,spacing,name,factor,lib,memdir,local,kind,repair if fixed else None)
            else:
                tree=assign(8,'shared',buffer=name,spacing_um=spacing)['per_source_bit']
                path=D/(f'{kind}_{name}_{spacing}_{factor}'+('_repair' if fixed else ''))
                logic=mapped_logic(group,booth,tree) if kind=='code' else scale_logic(proj,tree)
                v,s=compose(logic,tree,name,factor,kind)
                if fixed:
                    v=resize(v,repair)
                for f,x in [('direct.v',v),('direct.spef',s),('run.tcl',TCL)]:
                    if (path/f).read_text()!=x:
                        raise ValueError('stale STA trial')
            result=analyze(path,kind,tree,buffers[name],capacitance,factor,limits,cap_by_direction)
            if local:
                expected=181808 if kind=='code' else 5904
                if result['local']['checked_outputs']!=expected:
                    raise ValueError('local output count')
                if kind=='code' and not fixed:
                    repair=load_violations((path/'sta.log').read_text(),limits)
                    if Counter(repair.values())!=dict(NOR3_X1=512,NOR4_X1=8):
                        raise ValueError('unrecognized mapped drivers')
                elif result['local']['overloaded_by_cell']:
                    raise ValueError('unresolved local loads')
            result.update(buffer=name,spacing_um=spacing,rc_scale=factor,repaired=fixed)
            cases.append(result)
            print(kind,name,spacing,factor,'resized' if fixed else 'mapped',
                  result['setup_ns'],result['hold_ns'],result['broadcast_load_violations'],flush=True)
    return dict(cases=cases,rtl_sha256=rtl_id(),mapped_sha256=mapped['mapped_sha256'],
                netlist_sha256=mapped['netlist_sha256'],source_sha256=digest(Path(__file__)),
                topology_sha256=digest(ROOT/'tools/shared_route.py'),lib_sha256=LIB_SHA,
                opensta=subprocess.check_output(['sta','-version'],text=True).strip(),
                period_ns=4.0,code_inputs=512,scale_inputs=128,clusters=8,
                group_capacitance_audit='first base per kind, every resized case',
                repair=repair_summary(repair,lib),
                groups={'a':'accumulators','p':'partials','s':'scale registers','c':'control'},
                coverage='one of two identical four-token halves, all 8 clusters',
                conditions='typical clocked SRAM, ideal clocks, M7/M5 SPEF, local default wire load',
                extracted=False,full_netlist=False,signoff=False)


if __name__=='__main__':
    import argparse
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--lib',type=Path,default=LIB)
    parser.add_argument('--memdir',type=Path,default=MEMDIR)
    args=parser.parse_args()
    write(OUT/'shared_direct_timing.json',report(args.lib.resolve(),args.memdir.resolve()))
