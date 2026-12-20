"""Full-hierarchy clock gate, load, and setup/hold screening for the one-wave array."""
import argparse
from collections import Counter,defaultdict
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess
from . import shared_control as sc
from .edge_common import BUILD,OUT,ROOT,digest,edge_id
from .edge_map import STUB
from .shared_common import write
from .shared_route import topology
from .shared_map import expand
from .array_map import MACROS,LIB_SHA

TOP='ick_edge_array'
STORE='ick_compact_store'
SPLIT='ick_edge_split'
ICG='CLKGATETST_X4'
LIB,MEM=sc.LIB,sc.MEM
TCL=ROOT/'constraints/edge_control.tcl'
MAP=OUT/'edge_map.json'
N=1280
FAB=topology(8,'shared',spacing_um=528,buffer='BUF_X4')
D=BUILD/'control'


def design(narrow):
    report=json.loads(MAP.read_text())
    if (report['rtl_sha256']!=edge_id() or report['lib_sha256']!=LIB_SHA or
            report['stub_sha256']!=digest(STUB)):
        raise ValueError('stale map')
    case,=[c for c in report['cases'] if c['narrow']==narrow]
    d=BUILD/('narrow' if narrow else 'wide')
    if digest(d/'mapped.json')!=case['mapped_sha256'] or digest(d/'netlist.v')!=case['netlist_sha256']:
        raise ValueError('stale netlist')
    obj=json.loads((d/'mapped.json').read_text())
    mods=obj['modules']
    for k in (ICG,'AND2_X4'):
        if 'blackbox' not in mods.pop(k)['attributes']:
            raise ValueError('not a blackbox')
    aliased={sc.simple(k):v for k,v in mods.items()}
    if len(aliased)!=len(mods): raise ValueError('duplicate module names')
    obj['modules']=aliased
    for mod in aliased.values():
        for cell in mod['cells'].values(): cell['type']=sc.simple(cell['type'])
    if expand(aliased,TOP)!=Counter(case['cells']):
        raise ValueError('unexpected leaf cell count')
    return obj,case


def sta(directory,lib,mem,factor,prop):
    log=directory/f'load{factor}_p{int(prop)}.log'
    env=dict(os.environ,ICK_LIB=str(lib),ICK_MEMDIR=str(mem),FACTOR=str(factor),PROP=str(int(prop)))
    with log.open('w') as out:
        subprocess.run(['sta','-no_init','-no_splash','-exit',str(TCL)],cwd=directory,env=env,
                       stdout=out,stderr=subprocess.STDOUT,preexec_fn=sc.limit_address_space,
                       timeout=420,check=True)
    return log.read_text()


def view(mods):
    # Reuse the hierarchical pin walker with its expected labels in a local
    # view. No module renames are made in the emitted implementation.
    lookup={TOP:sc.TOP,STORE:'ick_activation_store'}
    result={lookup.get(n,n):m for n,m in mods.items()}
    top=result[sc.TOP]
    cells=top['cells'].copy()
    cells['activations']=dict(cells['activations'],type='ick_activation_store')
    result[sc.TOP]=dict(top,cells=cells)
    return result


def inventory(mods,drivers,sinks):
    pins,nets,mult=sc.inventory(view(mods),drivers,sinks)
    rows=[]
    for name,bit,label,drv,cat,n,cap,load,limit,k in nets:
        if drv[0]==ICG or label.startswith('edge_clk_'): cat='clock'
        if label.startswith(('high[','low[','edge_trunk_')): cat='branch'
        if name==SPLIT and label.startswith(('pass[','edge_en_')): cat='isolation_enable'
        if drv[0]=='constant': cat='constant'
        rows.append((name,bit,label,drv,cat,n,cap,load,limit,k))
    return pins,rows,mult


def summary(info):
    result=sc.summarize(info)
    result['gated_clocks']={}
    for mod,bit,label,drv,cat,n,cap,load,limit,k in info[1]:
        if drv[0]==ICG:
            result['gated_clocks'][label]=dict(fanout=n,pin_fF=round(cap,5),
                    with_wire_fF=round(load,5),limit_fF=limit)
    if len(result['gated_clocks'])!=16: raise ValueError('missing clock domain')
    for group in result['classes'].values():
        row=group['worst_load']
        row['module']={sc.TOP:TOP,'ick_activation_store':STORE}.get(row['module'],row['module'])
    return result


class Edits:
    def __init__(self,mods):
        self.mods=mods
        self.change={}
        self.resize=set()
        self.next={name:max(bit for val in m['netnames'].values() for bit in val['bits']
                            if type(bit)==int)+1 for name,m in mods.items() if name not in MACROS}

    def add(self,module,source,key,kind):
        z=self.next[module]
        self.next[module]+=1
        mod=self.mods[module]
        if key in mod['cells'] or key+'_net' in mod['netnames']:
            raise ValueError('buffer name collision')
        self.change[module,z]=(source,key,kind)
        mod['cells'][key]=dict(hide_name=0,type=kind,parameters={},attributes={},
                              connections={'A':[source],'Z':[z]},port_directions={'A':'input','Z':'output'})
        mod['netnames'][key+'_net']=dict(hide_name=0,bits=[z],attributes={})
        return z

    def connect(self,module,b,bit,refs):
        for cell,pin,i in refs:
            row=self.mods[module]['cells'][cell]['connections'][pin]
            if row[i]!=b: raise ValueError('bad sink pin')
            row[i]=bit
            if pin=='A' and cell.startswith('edge_clk_leaf_'):
                output=self.mods[module]['cells'][cell]['connections']['Z'][0]
                if self.change[module,output]!=(b,cell,'CLKBUF_X3'):
                    raise ValueError('clock leaf source')
                self.change[module,output]=(bit,cell,'CLKBUF_X3')

    def graph(self):
        # Hash ports and cell pins after contracting all inserted buffers
        # and reverting the recorded drive-only MUX substitutions.
        h=sha256()
        used=set()
        inserted={(m,key) for (m,z),(b,key,k) in self.change.items()}
        for name,mod in sorted(self.mods.items()):
            h.update(repr((name,mod['ports'])).encode())
            for key,cell in sorted(mod['cells'].items()):
                kind=cell['type']
                if (name,key) in inserted:
                    p=cell['connections']
                    if self.change[name,p['Z'][0]]!=(p['A'][0],key,kind):
                        raise ValueError(('incorrect inserted buffer',key,p))
                    continue
                if (name,key) in self.resize:
                    if kind!='MUX2_X2': raise ValueError('incorrect MUX replacement')
                    kind='MUX2_X1'
                connections={}
                for pin,arr in cell['connections'].items():
                    norm=[]
                    for b in arr:
                        path=set()
                        while (name,b) in self.change:
                            if b in path: raise ValueError('buffer cycle')
                            path.add(b)
                            used.add((name,b))
                            b=self.change[name,b][0]
                        norm.append(b)
                    connections[pin]=norm
                h.update(repr((key,kind,cell['parameters'],connections)).encode())
        if used!=set(self.change): raise ValueError('dangling buffer')
        return h.hexdigest()

    def branch(self,narrow):
        store=self.mods[STORE]
        out=set(store['ports']['rd_data']['bits'])
        if not narrow:
            for key,c in store['cells'].items():
                if c['type']=='MUX2_X1' and c['connections']['Z'][0] in out:
                    self.resize.add((STORE,key))
                    c['type']='MUX2_X2'
            if len(self.resize)!=1024: raise ValueError('missing data MUX')
        top=self.mods[TOP]
        split=self.mods[SPLIT]
        bus=top['cells']['isolate.branches']['connections']
        for i in range(N):
            nets={'b0':bus['low'][i],'b3':bus['high'][i]}
            for node,edges in FAB.items():
                if node=='root': continue
                for e in edges:
                    dest=e['dst']
                    if dest.startswith('q'):
                        lane=int(dest[1:])
                        self.connect(TOP,bus['high' if lane>=4 else 'low'][i],nets[node],
                                     [(f'cluster[{lane}].lane','bus',i)])
                    else:
                        nets[dest]=self.add(TOP,nets[node],f'edge_trunk_{i}_{dest}','BUF_X4')
        for side,p in zip(('left','right'),split['netnames']['pass']['bits'],strict=True):
            root=self.add(SPLIT,p,f'edge_en_{side}_root','BUF_X8')
            for j in range(5):
                mid=self.add(SPLIT,root,f'edge_en_{side}_{j}_mid','BUF_X4')
                for k in range(16):
                    g=j*16+k
                    leaf=self.add(SPLIT,mid,f'edge_en_{side}_{g}_leaf','BUF_X4')
                    self.connect(SPLIT,p,leaf,[(f'gate[{16*g+i}].{side}','A2',0) for i in range(16)])

    def controls(self,info):
        subset=info[0],[x for x in info[1] if x[4] not in ('isolation_enable','branch') and not (x[4]=='reset' and x[5]==1)],info[2]
        todo=sc.targets(view(self.mods),subset)
        by_net=defaultdict(list)
        for (name,b,cat,inst,pin,i),(n,cap) in sorted(todo.items()):
            by_net[name,b,cat].append((inst,pin,i,n,cap))
        stats=Counter()
        for (name,b,cat),pins in by_net.items():
            real={sc.TOP:TOP,'ick_activation_store':STORE}.get(name,name)
            chunks=[]
            fanout=load=0
            for inst,pin,i,n,cap in pins:
                if not chunks or fanout+n>12 or load+cap>36:
                    chunks.append([])
                    fanout=load=0
                chunks[-1].append((inst,pin,i))
                fanout+=n
                load+=cap
            for group in chunks:
                z=self.add(real,b,'edge_fix_'+str(len(self.change)),'BUF_X2')
                self.connect(real,b,z,group)
                stats[cat]+=info[2][name]
        return dict(stats)

    def clocks(self):
        # One X3 per SRAM and up to 24 DFFs per leaf. Two buffer levels
        # below every ICG. Grouping never divides a child clock port.
        second=defaultdict(list)
        for name in ('ick_weight_store','w4a8_group','ick_reduce','ick_projection',STORE,
                     'ick_shared_flow','ick_edge_split',TOP):
            mod=self.mods[name]
            b=mod['ports']['clk']['bits'][0]
            ffs=[]
            groups=[]
            for key,c in sorted(mod['cells'].items()):
                if c['type']=='DFF_X1' and c['connections']['CK']==[b]:
                    ffs.append((key,'CK',0))
                if c['type'] in MACROS and c['connections']['clk']==[b]:
                    groups.append([(key,'clk',0)])
            for i in range(0,len(ffs),24): groups.append(ffs[i:i+24])
            for j,refs in enumerate(groups):
                key=f'edge_clk_leaf_{j}'
                z=self.add(name,b,key,'CLKBUF_X3')
                self.connect(name,b,z,refs)
                second[name].append((key,'A',0))
        for name in ('ick_weight_store','ick_projection'):
            b=self.mods[name]['ports']['clk']['bits'][0]
            rows=[second[name][j:j+18] for j in range(0,len(second[name]),18)]
            if name=='ick_projection':
                for key,c in self.mods[name]['cells'].items():
                    if c['type'] in ('pe04','ick_reduce'): rows.append([(key,'clk',0)])
            for j,refs in enumerate(rows):
                z=self.add(name,b,f'edge_clk_mid_{j}','CLKBUF_X3')
                self.connect(name,b,z,refs)

    def delay_inputs(self):
        # Shared at the block boundary to avoid paying for delay at each
        # replica of a write data pin. This does not alter the latency in cycles.
        lengths=dict(w_data=6,w_scale=5,w_tile=4,w_epoch=4,w_valid=3,w_slot=2,w_last=2,
                     a_scale=2,a_data=2,rst_n=2,out_ready=2)
        mod=self.mods[TOP]
        refs=defaultdict(list)
        for name,c in mod['cells'].items():
            for pin,arr in c['connections'].items():
                for i,b in enumerate(arr):
                    refs[b].append((name,pin,i))
        for port,n in lengths.items():
            for i,src in enumerate(mod['ports'][port]['bits']):
                z=src
                for j in range(n):
                    z=self.add(TOP,z,f'edge_io_{port}_{i}_{j}','CLKBUF_X1')
                self.connect(TOP,src,z,refs[src])
        return lengths


def loads(factor):
    groups=[]
    for node,edges in FAB.items():
        if node in ('root','b0','b3'):
            name={'root':'bus','b0':'low','b3':'high'}[node]
            query='{'+ ' '.join(f'{name}[{i}]' for i in range(N))+'}'
        else:
            query=f'edge_trunk_*_{node}_net'
        groups.append((node,query,N,sum(e['c_ff'] for e in edges)))
    for name,n,c in [('root',2,1484*4/5*.0945346),('mid',10,1484/5*15/16*.114168),
                     ('leaf',160,1484/80*15/16*.114168)]:
        groups.append(('en_'+name,f'isolate.branches/edge_en_*_{name}_net',n,c))
    lines=[]
    for key,query,n,c in groups:
        lines.extend([f'set wires [get_nets {query}]',f'puts "WIRES {key} [llength $wires]"',
                      f'if {{[llength $wires]!={n}}} {{exit 3}}',f'set group({key}) $wires',f'set_load {c*factor} $wires'])
    return '\n'.join(lines)+'\n'


def prepare(narrow,lib,mem,delay=True):
    areas,drivers,sinks=sc.libraries(lib,mem)
    obj,case=design(narrow)
    mods=obj['modules']
    edits=Edits(mods)
    graph=edits.graph()
    raw=inventory(mods,drivers,sinks)
    before=summary(raw)
    edits.branch(narrow)
    edits.clocks()
    lengths=edits.delay_inputs() if delay else {}
    controls=edits.controls(inventory(mods,drivers,sinks))
    repaired=inventory(mods,drivers,sinks)
    after=summary(repaired)
    if edits.graph()!=graph: raise ValueError('connectivity changed')
    diff=expand(mods,TOP)
    diff.subtract(Counter(case['cells']))
    delta={k:v for k,v in sorted(diff.items()) if v}
    area=round(sum(areas[k]*v for k,v in delta.items()),3)
    d=D/('narrow' if narrow else 'wide')/('final' if delay else 'fixed')
    sc.emit(obj,d)
    for factor in (1,2):
        (d/f'load{factor}.tcl').write_text(loads(factor))
    print(narrow,delta,area,'over',before['over_with_wire'],after['over_with_wire'])
    print('remaining',[(n,l,k,f,round(p,3),round(w,3),x,t) for n,b,l,dr,k,f,p,w,x,t in repaired[1] if x and w>x][:12])
    return dict(narrow=narrow,raw_sha256=case['mapped_sha256'],fixed_sha256=digest(d/'fixed.json'),
                fixed_verilog_sha256=digest(d/'fixed.v'),contracted_graph_sha256=graph,
                before=before,after=after,control_by_class=controls,cell_delta=delta,input_delay_cells=lengths,
                incremental_area_um2=area,cell_plus_macro_um2=round(case['mapped_area_um2']+area,3))


def capacitances(mods,lib,mem):
    from .shared_direct_sta import liberty_capacities
    _,drivers,sinks=sc.libraries(lib,mem)
    pairs=liberty_capacities(lib)
    caps={}
    for edge in (0,1):
        leaf={pin:pairs.get(pin,(value,value))[edge] for pin,value in sinks.items()}
        for name,_,label,drv,cat,n,cap,load,limit,count in inventory(mods,drivers,leaf)[1]:
            if cat not in ('branch','activation_trunk','isolation_enable') or label.startswith('pass['):
                continue
            full=('isolate.branches/' if name==SPLIT else '')+label
            if cat=='activation_trunk': key='root'
            elif label.startswith('low['): key='b0'
            elif label.startswith('high['): key='b3'
            elif cat=='branch': key=label.split('_')[-2]
            else: key='en_'+label.split('_')[-2]
            if edge==1:
                k,t,l,c=caps[full]
                if (k,t,l)!=(key,drv[0],limit):
                    raise ValueError('different nets between edges')
                cap=max(c,cap)
            caps[full]=(key,drv[0],limit,cap)
    if len(caps)!=10412:
        raise ValueError('branch coverage')
    return caps


def check_loads(text,caps,factor):
    rows=re.findall(r'^LOAD (\S+) (\S+) (\S+)$',text,re.M)
    if not factor:
        if rows: raise ValueError('unexpected external loads')
        return {}
    wire={node:sum(x['c_ff'] for x in edges) for node,edges in FAB.items()}
    wire.update(en_root=1484*.8*.0945346,en_mid=(1484/5)*(15/16)*.114168,
                en_leaf=(1484/80)*(15/16)*.114168)
    if len(rows)!=10412 or set(p for n,p,x in rows)!=set(caps):
        raise ValueError('incomplete net coverage')
    groups=defaultdict(list)
    error=0.
    for node,pin,x in rows:
        key,cell,limit,load=caps[pin]
        val=float(x)
        if key!=node or not 0<val<1000:
            raise ValueError('invalid annotated capacitance')
        error=max(error,abs(val-load-factor*wire[node]))
        groups[node+'/'+cell].append((val,limit))
    if error>.001: raise ValueError(('wire load mismatch in fF',error))
    by_type={k:dict(nets=len(v),max_fF=round(max(v)[0],6),limit_fF=v[0][1],
                    over=sum(a>b for a,b in v)) for k,v in sorted(groups.items())}
    return dict(verified=len(rows),max_error_fF=round(error,7),
                over_limit=sum(v['over'] for v in by_type.values()),by_node=by_type)


def classify(mods):
    if (mods[TOP]['ports']['out_mask']['bits'][0]!='1' or
            mods[TOP]['ports']['out_wave']['bits']!=['0','0'] or
            mods[STORE]['ports']['a_fault']['bits'][3]!='0' or
            mods['ick_weight_store']['ports']['w_fault']['bits'][3]!='0'):
        raise ValueError('status constants')
    const={'a_fault[3]','out_mask[0]','out_wave[0]','out_wave[1]'}|{f'w_fault[{4*i+3}]' for i in range(8)}
    scan=set()
    gates=set()
    signals=set()
    def visit(mod,path):
        for k,c in mods[mod]['cells'].items():
            full=path+k+'/'
            if c['type'] in MACROS:
                for pin,bits in c['connections'].items():
                    if pin=='clk': continue
                    for i,b in enumerate(bits):
                        ref=full+pin+(f'[{i}]' if len(bits)>1 else '')
                        if pin=='w_mask_in':
                            if b!='1': raise ValueError('write mask')
                            const.add(ref)
                        elif ref in ('activations/scale_ram/addr_in[5]','activations/scale_ram/addr_in[6]'):
                            if b!='0': raise ValueError('scale alignment')
                            const.add(ref)
                        else:
                            if type(b)!=int: raise ValueError('unrecognized tied signal')
                            signals.add(ref)
            elif c['type']==ICG:
                scan.add(full+'SE')
                gates.add(full+'E')
                if c['connections']['SE']!=mods[mod]['ports']['scan_enable']['bits']:
                    raise ValueError('missing local scan connection')
            elif c['type'] in mods:
                if c['type']=='ick_edge_gate' and c['connections']['scan_enable']!=mods[TOP]['ports']['scan_enable']['bits']:
                    raise ValueError('broken scan chain')
                visit(c['type'],full)
    visit(TOP,'')
    if len(gates)!=16 or len(scan)!=16: raise ValueError('ICG coverage')
    return const,scan,gates,signals


def parse(text,factor,prop,keys,caps):
    const,scan,gates,signals=keys
    warnings=re.findall(r'^(?:Error|Warning):.*$',text,re.M)
    expected=['Warning: There is 1 input port missing set_input_delay.',
              f'Warning: There are {len(const|scan)} unconstrained endpoints.']
    if (not text.startswith('IO 3254 3252 2490\n') or not text.strip().endswith('DONE')
            or warnings!=expected or '  scan_enable\n'+expected[1] not in text):
        raise ValueError(('unexpected STA diagnostics',warnings[:4]))
    listed=text.split('CHECK\n')[1].split('PORTS\n')[0].splitlines()[3:]
    if {p.strip() for p in listed}!=const|scan:
        raise ValueError('unconstrained dynamic endpoints')
    paths=defaultdict(dict)
    for block in text.split('PORTS\n')[1].split('NEGATIVE\n')[0].split('PATH ')[1:]:
        name,mode=block.splitlines()[0].split()
        slack,=re.findall(r'^\s*(-?[\d.]+)\s+slack \(',block,re.M)
        end=re.search(r'Endpoint: (\S+)',block)[1]
        if name!='all' and (end+'/E'!=name or 'clock gating-check end-point' not in block or
                           ('library setup time' if mode=='max' else 'library hold time') not in block):
            raise ValueError('missing integrated gate check')
        paths[name][mode]=dict(start=re.search(r'Startpoint: (\S+)',block)[1],
                              end=end,slack_ns=float(slack))
    if (set(paths)!=gates|{'all'} or any(set(v)!={'max','min'} for v in paths.values())
            or 'GATES 16\n' not in text):
        raise ValueError('missing max/min path')
    allpaths=paths.pop('all')
    gate_min={mode:min(v[mode]['slack_ns'] for v in paths.values()) for mode in ('max','min')}
    bad=Counter()
    if prop:
        negative=text.split('NEGATIVE\n')[1].split('PULSE\n')[0].strip()
        for row in negative.splitlines()[3:]:
            fields=row.split()
            if not fields: continue
            if len(fields)!=5 or float(fields[-1])>0: raise ValueError('unexpected hold path')
            label=fields[0].split('[')[0] if fields[1]=='(input)' else 'internal'
            bad[label]+=1
        if sum(bad.values())>=30000 or bool(bad)!=(allpaths['min']['slack_ns']<0):
            raise ValueError('truncated negative paths')
    slew=text.split('SLEW\n')[1].split('LOAD\n')[0].count('(VIOLATED)')
    pulse=text.split('PULSE\n')[1].split('GATING\n')[0].count('(VIOLATED)')
    gating=text.split('GATING\n')[1].split('SLEW\n')[0].count('(VIOLATED)')
    ram={}
    for name,value in re.findall(r'^RAM (\S+) (\S+)$',text,re.M):
        if name in const: continue
        v=float(value)
        if not 0<=v<1000 or (name in ram and ram[name]!=v): raise ValueError('bad slew')
        ram[name]=v
    if set(ram)!=signals: raise ValueError(('missing RAM pins',len(ram),len(signals)))
    loads=check_loads(text,caps,factor)
    setup=allpaths['max']['slack_ns']
    hold=allpaths['min']['slack_ns']
    ok=(min(setup,hold,*gate_min.values())>=0 and
        not (slew or pulse or gating or loads.get('over_limit',0)) and max(ram.values())<=.227)
    return dict(wire_cap_factor=factor,propagated_clock=prop,setup_ns=setup,hold_ns=hold,
                worst_paths=allpaths,clock_gating_setup_ns=gate_min['max'],clock_gating_hold_ns=gate_min['min'],
                clock_gating_paths=dict(sorted(paths.items())),negative_hold_endpoints_by_launch=dict(bad),
                tied_endpoints=len(const),static_scan_endpoints=len(scan),dynamic_unconstrained=0,
                transition_violations=slew,pulse_or_period_violations=pulse,gating_violations=gating,
                ram_pins=len(ram),ram_over_227ps=sum(v>.227 for v in ram.values()),
                max_ram_slew_ns=round(max(ram.values()),7),broadcast=loads,passes_timing_screen=ok)


def provenance(lib,mem):
    # Explicitly qualify every cell used in structural contraction.
    src=lib.read_text()
    for k in ('CLKBUF_X1','CLKBUF_X3','BUF_X2','BUF_X4','BUF_X8','MUX2_X1','MUX2_X2'):
        body=src.split('  cell ('+k+') {')[1].split('  cell (')[0]
        expected='((S & B) | (A & !S))' if k.startswith('MUX2') else 'A'
        if re.findall(r'\bfunction\s*:\s*"([^"]+)"',body)!=[expected]:
            raise ValueError('unrecognized transfer function '+k)
    paths=[ROOT/'tools'/name for name in ('edge_map.py','edge_common.py','shared_control.py',
                                         'shared_route.py','shared_direct_sta.py','shared_map.py')]
    return dict(rtl_sha256=edge_id(),stub_sha256=digest(STUB),lib_sha256=digest(lib),
                macro_sha256={k:digest(mem/(k+'.lib')) for k in MACROS},map_sha256=digest(MAP),
                script_sha256=digest(Path(__file__)),tcl_sha256=digest(TCL),
                dependencies_sha256={p.name:digest(p) for p in paths})


def screen(directory,lib,mem,options):
    design_hash=digest(directory/'fixed.json')
    net_hash=digest(directory/'fixed.v')
    mods=json.loads((directory/'fixed.json').read_bytes())['modules']
    keys=classify(mods)
    caps=capacitances(mods,lib,mem) if any(f for f,p in options) else {}
    results=[]
    for factor,prop in options:
        if factor and (directory/f'load{factor}.tcl').read_text()!=loads(factor):
            raise ValueError('changed wire loads')
        result=parse(sta(directory,lib,mem,factor,prop),factor,prop,keys,caps)
        print(directory.parent.name,directory.name,'C',factor,'propagated',prop,
              'setup',result['setup_ns'],'hold',result['hold_ns'],flush=True)
        results.append(result)
    if design_hash!=digest(directory/'fixed.json') or net_hash!=digest(directory/'fixed.v'):
        raise ValueError('implementation changed during STA')
    return results


def audit(lib,mem):
    start=provenance(lib,mem)
    wide=D/'wide'
    raw_design,base=design(False)
    sc.emit(raw_design,wide/'raw')
    raw,=screen(wide/'raw',lib,mem,[(0,False)])
    trial=prepare(False,lib,mem,False)
    partial,=screen(wide/'fixed',lib,mem,[(2,True)])
    cases=[]
    for narrow in (False,True):
        case=prepare(narrow,lib,mem)
        if not narrow:
            if (case['contracted_graph_sha256']!=trial['contracted_graph_sha256'] or
                    case['before']!=trial['before']):
                raise ValueError('changed baseline')
            case['raw']=raw
            case['before_input_delays']=dict(fixed_sha256=trial['fixed_sha256'],
                    fixed_verilog_sha256=trial['fixed_verilog_sha256'],
                    area_um2=trial['cell_plus_macro_um2'],timing=partial)
        directory=D/('narrow' if narrow else 'wide')/'final'
        case['screens']=screen(directory,lib,mem,[(2,True)] if narrow else [(2,True),(1,True),(2,False)])
        case['passes_screen']=(case['after']['over_with_wire']==0 and
                               all(r['passes_timing_screen'] for r in case['screens']))
        cases.append(case)
    if start!=provenance(lib,mem):
        raise ValueError('stale inputs')
    return dict(**start,opensta=subprocess.check_output(['sta','-version'],text=True).strip(),
                yosys=subprocess.check_output(['yosys','-V'],text=True).strip(),
                period_ns=4.0,corner='Nangate45 TT 1.10 V 25 C and abstract FakeRAM',
                method='Hierarchical pre-layout timing, explicit buffer trees, broadcast lumped wire C',
                scan_enable=0,clock_gates=base['clock_gates'],placement=False,extracted_rc=False,
                signoff=False,cases=cases)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--lib',type=Path,default=LIB)
    parser.add_argument('--memdir',type=Path,default=MEM)
    parser.add_argument('--out',type=Path,default=OUT/'edge_control.json')
    args=parser.parse_args()
    write(args.out,audit(args.lib.resolve(),args.memdir.resolve()))
