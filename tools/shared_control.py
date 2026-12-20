"""Audit hierarchical signal loads and screen eight-cluster control timing."""
import argparse
from collections import Counter, defaultdict
from functools import lru_cache
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import resource
import subprocess

from .shared_common import ROOT, BUILD, OUT, digest, rtl_id, write
from .shared_map import expand, cell_areas
from .array_map import MACROS, LIB_SHA

TOP='ick_shared_array'
LIB=ROOT/'build/pe/deps/verified.lib'
MEM=ROOT/'build/array/lib'
BUF='BUF_X2'
FOCUS=('advance','step','a_read','w_read','wave_done','run','group_commit','rst_n','clk')
PERIOD=4.0


def libraries(lib,memdir):
    files=[lib]
    for name,(_,sha) in MACROS.items():
        f=memdir/(name+'.lib')
        if digest(f)!=sha:
            raise ValueError('unrecognized memory library')
        files.append(f)
    areas=cell_areas(lib)
    drivers={}
    sinks={}
    for path in files:
        src=path.read_text()
        if not re.search(r'capacitive_load_unit\s*\(1,ff\)',src):
            raise ValueError('incompatible units')
        for body in re.split(r'(?m)^\s*cell\s*\(',src)[1:]:
            cell=body.split(')')[0]
            if cell in (BUF,'BUF_X1') and re.findall(r'\bfunction\s*:\s*"([^"]+)"',body)!=['A']:
                raise ValueError('identity buffers required')
            for block in re.split(r'(?m)^\s*(?:pin|bus)\s*\(',body)[1:]:
                key=cell,block.split(')')[0]
                cap=re.search(r'\bmax_capacitance\s*:\s*([\d.]+)',block)
                if cap: drivers[key]=float(cap[1])
                if re.search(r'\bdirection\s*:\s*input\b',block):
                    cap=re.search(r'\bcapacitance\s*:\s*([\d.]+)',block)
                    if cap: sinks[key]=float(cap[1])
    return areas,drivers,sinks


@lru_cache(None)
def wire_cap(fanout):
    # Locked Nangate45 5K_hvratio_1_1 default. Scalar pin cap and a
    # fanout-based wire term only. This cannot model cross-die distances.
    lengths=(0.,1.7460,3.9394,6.4626,9.2201,11.9123,14.8358,18.6155,22.6727,
             25.4842,(25.4842+27.0320)*.5,27.0320)
    return .1774*(lengths[fanout] if fanout<=11 else 27.032+5*(fanout-11))


def simple(name):
    return re.search(r'\\(\w+)',name)[1] if name.startswith('$paramod') else name


def read_design(d,case):
    if digest(d/'mapped.json')!=case['mapped_sha256'] or digest(d/'netlist.v')!=case['netlist_sha256']:
        raise ValueError('stale netlist')
    design=json.loads((d/'mapped.json').read_text())
    orig=design['modules']
    mods={simple(k):v for k,v in orig.items()}
    if len(mods)!=len(orig):
        raise ValueError('module name collision')
    for mod in mods.values():
        for cell in mod['cells'].values():
            cell['type']=simple(cell['type'])
    design['modules']=mods
    if expand(mods,TOP)!=Counter(case['per_group_cells']):
        raise ValueError('cell census mismatch')
    return design


def inventory(mods,drivers,sinks):
    # Each local bit is enumerated once. A child port contributes its
    # internal pin loads to its parent's bit; multiplicities apply only
    # to nets private to a repeated module. Never count a port as a pin.
    mult=Counter()
    def count(mod,n):
        mult[mod]+=n
        for k,m in Counter(c['type'] for c in mods[mod]['cells'].values()).items():
            if k in mods and k not in MACROS: count(k,n*m)
    count(TOP,1)
    ins={}
    private=[]
    @lru_cache(None)
    def visit(name):
        mod=mods[name]
        keys=[b for p in mod['ports'].values() for b in p['bits'] if type(b)==int]
        if len(keys)!=len(set(keys)) and name!='ick_shared_flow':
            raise ValueError('port aliases unsupported')
        ports=set(keys)
        local_inputs={b for p in mod['ports'].values() if p['direction']=='input' for b in p['bits']}
        drv={}
        loads=defaultdict(list)
        labels={}
        def drive(b,t):
            if b in drv: raise ValueError('duplicate driver')
            drv[b]=t
        for net,info in mod['netnames'].items():
            if info['hide_name']: continue
            for i,b in enumerate(info['bits']):
                labels[b]=net+(f'[{i}]' if len(info['bits'])>1 else '')
        for instance,cell in mod['cells'].items():
            kind=cell['type']
            nested=kind in mods and kind not in MACROS
            if nested:
                children=visit(kind)
            aliases={}
            for pin,bits in cell['connections'].items():
                for i,b in enumerate(bits):
                    if type(b)!=int: continue
                    ref=(instance,pin,i)
                    if nested:
                        # Direct flow exports the same source on both W and A
                        # address/read ports. Count its own sinks only once.
                        child_bit=mods[kind]['ports'][pin]['bits'][i]
                        if type(child_bit)==int and child_bit in aliases:
                            if name!=TOP or kind!='ick_shared_flow':
                                raise ValueError('unexpected alias')
                            continue
                        aliases[child_bit]=b
                        drive_pin,n,c,signals=children[pin,i]
                        if drive_pin: drive(b,drive_pin)
                        if n: loads[b].append((ref,n,c,signals))
                    elif (kind,pin) in sinks:
                        cat=pin if kind in MACROS else 'logic'
                        loads[b].append((ref,1,sinks[kind,pin],frozenset([cat])))
                    else:
                        if (kind,pin) not in drivers: raise ValueError((kind,pin))
                        drive(b,(kind,pin))
        if name==TOP:
            ctl=mod['cells']['control']['connections']
            for pn in ('addr','read'):
                ra, rw='a_'+pn, 'w_'+pn
                child=mods['ick_shared_flow']['ports']
                if child[ra]['bits']==child[rw]['bits']:
                    for a,w in zip(ctl[ra],ctl[rw],strict=True):
                        if a in drv and w not in drv:
                            loads[a].extend(loads.pop(w,[]))
                        elif w in drv and a not in drv:
                            loads[w].extend(loads.pop(a,[]))
                        else: raise ValueError('bad shared read driver')
            for port,v in mod['ports'].items():
                for i,b in enumerate(v['bits']):
                    if type(b)!=int:continue
                    if v['direction']=='input': drive(b,('input',port))
                    else: loads[b].append(((None,port,i),1,3.898,frozenset(['external'])))
        agg={b:(drv.get(b),sum(x[1] for x in l),sum(x[2] for x in l),
                frozenset().union(*(x[3] for x in l))) for b,l in loads.items()}
        ins[name]=(loads,local_inputs,labels)
        for b,(driver,n,cap,signals) in agg.items():
            if b in ports and name!=TOP: continue
            if not driver: raise ValueError(('missing driver',name,b))
            label=labels.get(b,str(b))
            load=cap+wire_cap(n)
            limit=drivers.get(driver)
            if label=='clk': cat='clock'
            elif label=='rst_n': cat='reset'
            elif driver[0]=='input': cat='primary_input'
            elif name==TOP and label.startswith('bus['): cat='activation_trunk'
            elif 'addr_in' in signals: cat='macro_address'
            elif signals & {'we_in','ce_in'}: cat='macro_enable'
            elif 'wd_in' in signals: cat='macro_write_data'
            elif name in (TOP,'ick_shared_flow'): cat='global_logic'
            else: cat='local_logic'
            private.append((name,b,label,driver,cat,n,cap,load,limit,mult[name]))
        return {(p,i):agg.get(b,(drv.get(b),0,0,frozenset())) if type(b)==int
                else (('constant',b),0,0,frozenset())
                for p,x in mod['ports'].items() for i,b in enumerate(x['bits'])}
    visit(TOP)
    return ins,private,mult


def targets(mods,info):
    ins,nets,mult=info
    todo={}
    # Signal load screen includes a fanout-based wire allowance. Buffer
    # primary reset separately even though no on-block source is specified.
    for name,b,label,drv,cat,n,cap,load,limit,count in nets:
        if cat in ('clock','activation_trunk','primary_input'): continue
        if cat!='reset' and (not limit or load<=limit): continue
        for ref,n,cap,_ in ins[name][0][b]:
            inst,pin,i=ref
            if inst is None: continue
            c=mods[name]['cells'][inst]
            if c['type'] in mods and mods[c['type']]['ports'][pin]['direction']=='output':
                continue
            actual=c['connections'][pin][i]
            todo[name,actual,cat,inst,pin,i]=(n,cap)
    # Delay the primary-to-macro data bypasses. In these two modules the
    # only data pins targeted here come straight from a module input.
    for name in ('ick_weight_store','ick_activation_store'):
        loads,inputs,_=ins[name]
        for bit in sorted(inputs):
            for (inst,pin,i),n,cap,_ in loads.get(bit,[]):
                if pin=='wd_in' and mods[name]['cells'][inst]['type'] in MACROS:
                    todo[name,bit,'primary_data_hold',inst,pin,i]=(n,cap)
    return todo


def repair(mods,info,areas):
    todo=targets(mods,info)
    by_net=defaultdict(list)
    for (name,b,cat,inst,pin,i),(n,cap) in sorted(todo.items()):
        by_net[name,b,cat].append((inst,pin,i,n,cap))
    mult=info[2]
    changes={}
    stats=Counter()
    next_id={name:1+max(b for net in mod['netnames'].values() for b in net['bits'] if type(b)==int)
             for name,mod in mods.items() if name not in MACROS}
    for (name,b,cat),pins in by_net.items():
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
            mod=mods[name]
            cid='shared_repair_'+str(len(changes))
            z=next_id[name]
            next_id[name]+=1
            if cid in mod['cells'] or cid in mod['netnames']:
                raise ValueError('buffer name collision')
            changes[name,z]=(b,cid)
            mod['cells'][cid]=dict(hide_name=0,type=BUF,parameters={},attributes={},
                                   connections={'A':[b],'Z':[z]},port_directions={'A':'input','Z':'output'})
            mod['netnames'][cid+'_wire']=dict(hide_name=0,bits=[z],attributes={})
            for inst,pin,i in group:
                conn=mod['cells'][inst]['connections'][pin]
                if conn[i]!=b: raise ValueError('bad target')
                conn[i]=z
            stats[cat]+=mult[name]
    return changes,dict(buffer=BUF,cells=sum(stats.values()),by_class=dict(stats),
                        area_um2=round(areas[BUF]*sum(stats.values()),3))


def topology(mods,changes):
    h=sha256()
    used=set()
    inserted={(n,cid) for (n,z),(b,cid) in changes.items()}
    for name,mod in sorted(mods.items()):
        h.update(repr((name,mod['ports'])).encode())
        for key,cell in sorted(mod['cells'].items()):
            if (name,key) in inserted:
                pins=cell['connections']
                if cell['type']!=BUF or changes[name,pins['Z'][0]]!=(pins['A'][0],key):
                    raise ValueError('unexpected buffer')
                continue
            pins={}
            for p,bs in cell['connections'].items():
                pins[p]=[]
                for b in bs:
                    if (name,b) in changes:
                        used.add((name,b))
                        b=changes[name,b][0]
                    pins[p].append(b)
            h.update(repr((key,cell['type'],cell['parameters'],pins)).encode())
    if used!=set(changes): raise ValueError('unused buffer')
    return h.hexdigest()


def emit(design,d):
    d.mkdir(parents=True,exist_ok=True)
    (d/'fixed.json').write_text(json.dumps(design,separators=(',',':')))
    subprocess.run(['yosys','-ql','fixed.log','-p','read_json fixed.json; '
                    'write_verilog -noattr -noexpr -nohex -nodec fixed.v'],cwd=d,check=True,timeout=60)


def summarize(info):
    group=defaultdict(Counter)
    focus={}
    worst={}
    trunks=defaultdict(list)
    for mod,bit,label,drv,cat,n,cap,load,limit,count in info[1]:
        if drv[0]=='constant': cat='constant'
        group[cat].update(nets=count,sink_pins=n*count,
                          over_pin_only=count if limit and cap>limit else 0,
                          over_with_wire=count if limit and load>limit else 0)
        row=dict(module=mod,label=label,driver='/'.join(drv),fanout=n,pin_fF=round(cap,6),
                 with_wire_fF=round(load,6),max_cap_fF=limit)
        if cat not in worst or load>worst[cat]['with_wire_fF']:
            worst[cat]=row
        if mod==TOP and (label in FOCUS or label in ('seq_out[0]','out_epoch[0]',
                                                     'out_mask[1]','w_addr[0]','a_addr[0]')):
            focus[label]=row
        if cat=='activation_trunk':
            trunks['data' if int(label[4:-1])<1024 else 'scale'].append((n,cap))
    if len(trunks['data'])!=1024 or len(trunks['scale'])!=256:
        raise ValueError('missing activation bus bits')
    bus={}
    for kind,rows in trunks.items():
        caps=[c for _,c in rows]
        bus[kind]=dict(fanout_histogram=dict(sorted(Counter(n for n,_ in rows).items())),
                       min_pin_fF=round(min(caps),6),mean_pin_fF=round(sum(caps)/len(caps),6),
                       max_pin_fF=round(max(caps),6))
    return dict(classes={k:dict(**v,worst_load=worst[k]) for k,v in sorted(group.items())},
                over_pin_only=sum(x['over_pin_only'] for x in group.values()),
                over_with_wire=sum(x['over_with_wire'] for x in group.values()),
                activation_trunk=bus,control=focus)


TCL=ROOT/'constraints/shared_control.tcl'


def prepare(case,areas,drivers,sinks):
    relay=int(case['relay'])
    loc=BUILD/f'group8_r{relay}'
    design=read_design(loc,case)
    mods=design['modules']
    graph=topology(mods,{})
    info=inventory(mods,drivers,sinks)
    before=summarize(info)
    patch,buf=repair(mods,info,areas)
    if graph!=topology(mods,patch):
        raise ValueError('rewired nonbuffer logic')
    if expand(mods,TOP)!=Counter(case['per_group_cells'])+Counter({BUF:buf['cells']}):
        raise ValueError('unexpected cell-count delta')
    after=summarize(inventory(mods,drivers,sinks))
    if after['activation_trunk']!=before['activation_trunk'] or after['control']['clk']!=before['control']['clk']:
        raise ValueError('clock or A bus changed')
    d=BUILD/'shared_control'/str(relay)
    emit(design,d)
    return dict(relay=relay,mapped_sha256=case['mapped_sha256'],netlist_sha256=case['netlist_sha256'],
                topology_sha256=graph,matched_after_contracting_new_buffers=True,
                fixed_verilog_sha256=digest(d/'fixed.v'),before=before,after=after,repair=buf)


def check_constants(mods):
    if (mods[TOP]['ports']['out_mask']['bits'][0]!='1' or
            mods['ick_activation_store']['ports']['a_fault']['bits'][3]!='0' or
            mods['ick_weight_store']['ports']['w_fault']['bits'][3]!='0'):
        raise ValueError('changed status constants')
    constants={'out_mask[0]','a_fault[3]'}|{f'w_fault[{4*i+3}]' for i in range(8)}
    signals=set()
    def visit(mod,path):
        for name,c in mods[mod]['cells'].items():
            k=c['type']
            p=path+name+'/'
            if k in MACROS:
                for port,bits in c['connections'].items():
                    if port=='clk': continue
                    if port=='w_mask_in' and set(bits)!={'1'}:
                        raise ValueError('nonconstant macro mask')
                    dest=constants if port=='w_mask_in' else signals
                    for i in range(len(bits)):
                        dest.add(p+port+(f'[{i}]' if len(bits)>1 else ''))
            elif k in mods:
                visit(k,p)
    visit(TOP,'')
    if len(constants)!=7946 or len(signals)!=18889:
        raise ValueError('wrong RAM topology')
    return constants,signals


def parse_timing(log,relay,d):
    if not log.startswith('3253\n2490\n3252\nCHECK\n') or not log.strip().endswith('DONE'):
        raise ValueError('unexpected ports or incomplete STA')
    diagnostics=re.findall(r'^(?:Error|Warning):.*$',log,re.M)
    if diagnostics!=['Warning: There are 7946 unconstrained endpoints.']:
        raise ValueError('unexpected STA diagnostics '+str(diagnostics[:4]))
    constants,signals=check_constants(json.loads((d/'fixed.json').read_text())['modules'])
    listed=log.split('CHECK\n',1)[1].split('PORTS\n',1)[0].strip().splitlines()[1:]
    if {p.strip() for p in listed}!=constants:
        raise ValueError('unconstrained nonconstant pins')
    paths=defaultdict(dict)
    each=log.split('PORTS\n',1)[1].split('SLEW\n',1)[0].split('PATH ')[1:]
    for block in each:
        name,mode=block.splitlines()[0].split()
        if name=='advance' and relay==0 and 'No paths found.' in block:
            paths[name][mode]=None
            continue
        value,=re.findall(r'^\s*(-?[0-9.]+)\s+slack ',block,re.M)
        paths[name][mode]=dict(slack_ns=float(value),
                               start=re.search(r'Startpoint: (\S+)',block)[1],
                               end=re.search(r'Endpoint: (\S+)',block)[1])
    if len(each)!=16 or any(set(p)!=set(('max','min')) for p in paths.values()):
        raise ValueError('missing path groups')
    slew=log.split('SLEW\n',1)[1].split('RAM\n',1)[0].strip()
    ram={}
    for name,v in re.findall(r'^RAM (\S+) (\S+)$',log,re.M):
        if name in constants: continue
        value=float(v)
        if not 0<=value<1000 or (name in ram and ram[name]!=value):
            raise ValueError('invalid RAM slew')
        ram[name]=value
    if set(ram)!=signals: raise ValueError('incomplete RAM check')
    worst=max(ram,key=ram.get)
    setup=paths['all']['max']['slack_ns']
    hold=paths['all']['min']['slack_ns']
    return dict(period_ns=PERIOD,setup_ns=setup,hold_ns=hold,paths=dict(paths),
                ignored_constant_endpoints=len(constants),dynamic_unconstrained=0,
                native_slew_violating_pins=slew.count('(VIOLATED)'),
                ram_pins_checked=len(ram),ram_slew_limit_ns=.227,worst_ram_pin=worst,
                worst_ram_slew_ns=round(ram[worst],7),ram_over_slew=sum(v>.227 for v in ram.values()),
                passes_screen=setup>=0 and hold>=0 and not slew and ram[worst]<=.227)


def limit_address_space():
    soft,hard=resource.getrlimit(resource.RLIMIT_AS)
    cap=2300000*1024
    resource.setrlimit(resource.RLIMIT_AS,(cap if soft==resource.RLIM_INFINITY else min(cap,soft),hard))


def run_sta(d,lib,memdir):
    env=dict(os.environ,ICK_LIB=str(lib),ICK_MEMDIR=str(memdir))
    job=subprocess.run(['sta','-no_init','-no_splash','-exit',str(TCL)],env=env,cwd=d,
                       timeout=360,preexec_fn=limit_address_space,text=True,
                       stdout=subprocess.PIPE,stderr=subprocess.STDOUT)
    (d/'sta.log').write_text(job.stdout)
    if job.returncode:
        raise RuntimeError('OpenSTA failed '+job.stdout[-900:])
    return job.stdout


def audit(lib,memdir):
    report=OUT/'shared_map.json'
    mapped=json.loads(report.read_text())
    if mapped['rtl_sha256']!=rtl_id() or mapped['lib_sha256']!=LIB_SHA:
        raise ValueError('stale shared mapping')
    params=libraries(lib,memdir)
    result=dict(rtl_sha256=rtl_id(),lib_sha256=LIB_SHA,macro_sha256=mapped['macro_sha256'],
                map_sha256=digest(report),script_sha256=digest(Path(__file__)),tcl_sha256=digest(TCL),
                opensta=subprocess.check_output(['sta','-version'],text=True).strip(),
                yosys=subprocess.check_output(['yosys','-V'],text=True).strip(),
                corner='Nangate45 typical 1.10 V 25 C, FakeRAM, ideal clock, default 5K wire load',
                scope='hierarchy-preserving local fanout repair, no extracted RC or A trunk additions',
                signoff=False,cases=[])
    for relay in (0,1):
        case,=[c for c in mapped['cases'] if c['n']==8 and c['relay']==relay]
        data=prepare(case,*params)
        d=BUILD/'shared_control'/str(relay)
        data['fixed_json_sha256']=digest(d/'fixed.json')
        data['timing']=parse_timing(run_sta(d,lib,memdir),relay,d)
        if (digest(d/'fixed.v')!=data['fixed_verilog_sha256'] or
                digest(d/'fixed.json')!=data['fixed_json_sha256']):
            raise ValueError('netlist changed during timing')
        result['cases'].append(data)
        print('relay',relay,'area',data['repair']['area_um2'],'setup',data['timing']['setup_ns'],
              'hold',data['timing']['hold_ns'],'timing screen',data['timing']['passes_screen'],flush=True)
    if (rtl_id()!=result['rtl_sha256'] or digest(report)!=result['map_sha256'] or
            digest(Path(__file__))!=result['script_sha256'] or digest(TCL)!=result['tcl_sha256']):
        raise ValueError('stale control audit')
    return result


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--lib',type=Path,default=LIB)
    parser.add_argument('--memdir',type=Path,default=MEM)
    parser.add_argument('--out',type=Path,default=OUT/'shared_control.json')
    args=parser.parse_args()
    write(args.out,audit(args.lib.resolve(),args.memdir.resolve()))
