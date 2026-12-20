"""Insert X4 activation trees into the control-repaired eight-cluster hierarchy."""
from collections import Counter, defaultdict
from hashlib import sha256
import json
from pathlib import Path
import argparse
import re
import os
import subprocess
import resource
from .shared_common import BUILD, OUT, digest, rtl_id, write
from .shared_control import LIB, MEM, TOP, libraries, emit, check_constants, expand
from .shared_route import assign
from .array_map import MACROS, LIB_SHA
from .shared_direct_sta import liberty_capacities

FAB=BUILD/'fabric'
INPUT=BUILD/'shared_control/0/fixed.json'
DRIVE='BUF_X4'
N=1280


def add(design,tree):
    mod=design['modules'][TOP]
    bus=mod['netnames']['bus']['bits']
    first=max(b for c in mod['cells'].values() for p in c['connections'].values()
              for b in p if type(b)==int)+1
    lanes=[mod['cells'][f'cluster[{i}].lane']['connections']['bus'] for i in range(8)]
    if (len(set(bus))!=N or any(x!=bus for x in lanes) or len(tree)!=8):
        raise ValueError('unexpected bus connectivity')
    added={}
    for i,root in enumerate(bus):
        nets={'root':root}
        for src,edges in tree.items():
            for e in edges:
                name=e['dst']
                bit=nets[src]
                if name.startswith('q'):
                    lanes[int(name[1:])][i]=bit
                else:
                    cell=f'fab{i}_{name}'
                    z=first+len(added)
                    nets[name]=z
                    added[z]=(bit,cell)
                    mod['cells'][cell]=dict(hide_name=0,type=DRIVE,parameters={},attributes={},
                            connections={'A':[bit],'Z':[z]},port_directions={'A':'input','Z':'output'})
                    mod['netnames'][cell+'_net']=dict(hide_name=0,bits=[z],attributes={})
    return added


def graph(mods,added):
    seen=set()
    ids={cell for _,cell in added.values()}
    h=sha256()
    def norm(bit):
        used=set()
        while bit in added:
            if bit in used:
                raise ValueError('fabric cycle')
            used.add(bit)
            seen.add(bit)
            bit=added[bit][0]
        return bit
    for name,mod in sorted(mods.items()):
        h.update(repr((name,mod['ports'])).encode())
        for key,c in sorted(mod['cells'].items()):
            pins=c['connections']
            if name==TOP and key in ids:
                if c['type']!=DRIVE or added[pins['Z'][0]]!=(pins['A'][0],key):
                    raise ValueError('bad inserted buffer')
                continue
            if name==TOP:
                pins={p:[norm(b) for b in bits] for p,bits in pins.items()}
            h.update(repr((key,c['type'],c['parameters'],pins)).encode())
    if seen!=set(added):
        raise ValueError('unused buffer')
    return h.hexdigest()


def prepare(lib,mem):
    src=digest(INPUT)
    design=json.loads(INPUT.read_text())
    mods=design['modules']
    areas,drivers,sinks=libraries(lib,mem)
    if not re.search(r'function\s*:\s*"A"',lib.read_text().split('cell (BUF_X4) {')[1].split('cell (')[0]):
        raise ValueError('nonidentity buffer')
    before=graph(mods,{})
    counts=expand(mods,TOP)
    tree=assign(8,'shared',spacing_um=528,buffer=DRIVE)['per_source_bit']
    added=add(design,tree)
    if before!=graph(mods,added) or len(added)!=8960 or expand(mods,TOP)!=counts+Counter({DRIVE:8960}):
        raise ValueError('rewiring detected')
    emit(design,FAB)
    files='; '.join(f'read_liberty -lib "{p}"' for p in [lib,*[mem/(m+'.lib') for m in MACROS]])
    subprocess.run(['yosys','-ql','reread.log','-p',files+'; read_verilog fixed.v; '
        'hierarchy -check -top ick_shared_array; write_json reread.json'],cwd=FAB,check=True,timeout=60)
    if digest(INPUT)!=src:
        raise ValueError('input changed during implementation')
    return tree,dict(control_fixed_sha256=src,contracted_graph_sha256=before,
                     buffers=len(added),buffer_area_um2=round(len(added)*areas[DRIVE],3),
                     fixed_sha256=digest(FAB/'fixed.json'),netlist_sha256=digest(FAB/'fixed.v'))


def fabric(tree,lib,mem):
    from functools import lru_cache
    mods=json.loads((FAB/'reread.json').read_text())['modules']
    _,drivers,sinks=libraries(lib,mem)
    @lru_cache(None)
    def refs(name):
        d=defaultdict(list)
        for k,c in mods[name]['cells'].items():
            for p,bits in c['connections'].items():
                for i,bit in enumerate(bits):
                    if type(bit)==int:
                        d[bit].append((k,c['type'],p,i))
        return d

    @lru_cache(None)
    def walk(name,bit):
        pins=[]
        for key,kind,p,index in refs(name)[bit]:
            if (kind,p) in sinks or (kind,p) in drivers:
                term=f'{key}:{p}' + (f'[{index}]' if kind in MACROS and p=='rd_out' else '')
                pins.append((term,kind,p))
            else:
                child=mods[kind]['ports'][p]['bits'][index]
                pins.extend((f'{key}/'+s,k,label) for s,k,label in walk(kind,child))
        return pins

    for i in range(N):
        for node,edges in tree.items():
            name=f'bus[{i}]' if node=='root' else f'fab{i}_{node}_net'
            net=mods[TOP]['netnames']['bus' if node=='root' else name]['bits'][i if node=='root' else 0]
            source=[]
            receivers=defaultdict(list)
            for terminal,kind,p in walk(TOP,net):
                if (kind,p) in drivers:
                    source.append((terminal,kind,p))
                elif terminal.startswith('fab'):
                    receivers[terminal.split(':')[0].split('_')[1]].append((terminal,kind,p))
                else:
                    q=re.match(r'cluster\[(\d+)\]\.lane/',terminal)[1]
                    receivers['q'+q].append((terminal,kind,p))
            if len(source)!=1 or set(receivers)!={e['dst'] for e in edges}:
                raise ValueError((name,source,receivers))
            yield name,source[0],[(e,receivers[e['dst']]) for e in edges]


TCL="""read_liberty $::env(ICK_LIB)
foreach name {fakeram45_1024x32 fakeram45_256x16 fakeram45_128x256} {
 read_liberty [file join $::env(ICK_MEMDIR) "$name.lib"]
}
read_verilog fixed.v
link_design ick_shared_array
create_clock -name core -period 4 [get_ports clk]
set_clock_uncertainty -setup 0.100 [get_clocks core]
set_clock_uncertainty -hold 0.030 [get_clocks core]
set data_inputs [get_ports {rst_n w_valid* w_slot* w_last* w_ok* w_epoch* w_tile* w_seq* w_data* w_scale* a_valid a_epoch* a_window* a_count* a_seq* a_last a_ok a_data* a_scale* cmd_valid cmd_mask* cmd_slot* cmd_epoch* cmd_tile* cmd_window* cmd_count* allow_read out_ready*}]
puts "IO [llength [all_inputs]] [llength $data_inputs] [llength [all_outputs]]"
set_input_delay -clock core -max 0.400 $data_inputs
set_input_delay -clock core -min 0.080 $data_inputs
set_output_delay -clock core -max 0.400 [all_outputs]
set_output_delay -clock core -min -0.030 [all_outputs]
set_input_transition 0.050 $data_inputs
set_load 3.898 [all_outputs]
source $::env(WIRE_TCL)
puts CHECK
check_setup -verbose
foreach mode {max min} {
 puts "PATH all $mode"
 report_checks -path_delay $mode -digits 7 -no_line_splits
}
puts SLEW
report_check_types -max_transition -all_violators -digits 7 -no_line_splits
set corner [sta::cmd_corner]
puts LOAD
foreach pin [get_pins {fab*/Z activations/*/rd_out*}] {
 set net [$pin net]
 set c [expr {max([$net capacitance rise $corner max],[$net capacitance fall $corner max])}]
 puts "LOAD [get_full_name $pin] [sta::capacitance_sta_ui $c]"
}
puts RAM
foreach pin [get_pins -hierarchical {*/addr_in* */wd_in* */ce_in */we_in */rd_out*}] {
  set v [lindex [$pin vertices] 0]
  set rise [lindex [$v slews rise] 1]
  set fall [lindex [$v slews fall] 1]
  puts "RAM [get_full_name $pin] [expr {max($rise,$fall)*1e9}]"
}
puts DONE
"""


def limit():
    resource.setrlimit(resource.RLIMIT_AS,(3400*1024**2,3400*1024**2))


def execute(factor,lib,mem):
    log=FAB/f'screen{factor}.log'
    with log.open('w') as out:
        subprocess.run(['sta','-no_init','-no_splash','-exit','run.tcl'],cwd=FAB,
                env=dict(os.environ,ICK_LIB=str(lib),ICK_MEMDIR=str(mem),WIRE_TCL=f'load{factor}.tcl'),
                stdout=out,stderr=subprocess.STDOUT,check=True,timeout=210,preexec_fn=limit)


def loads(tree,factor):
    lines=[]
    for node,edges in tree.items():
        pattern='{'+ ' '.join(f'bus[{i}]' for i in range(N))+'}' if node=='root' else f'fab*_{node}_net'
        load=factor*sum(e["c_ff"] for e in edges)
        lines+= [f'set wires [get_nets {pattern}]',f'puts "WIRES {node} [llength $wires]"',f'set_load {load} $wires']
    return '\n'.join(lines)+'\n'


def parse(factor,items,lib,mem):
    text=(FAB/f'screen{factor}.log').read_text()
    if (not text.startswith('IO 3253 3252 2490\n') or not text.strip().endswith('DONE') or
            re.findall(r'^(?:Warning|Error):.*$',text,re.M)!=['Warning: There are 7946 unconstrained endpoints.']):
        raise ValueError('unexpected diagnostics or port counts')
    if re.findall(r'^WIRES (\w+) 1280$',text,re.M)!=['root']+[f'b{i}' for i in range(7)]:
        raise ValueError('partial wire loads')
    const,required=check_constants(json.loads((FAB/'fixed.json').read_text())['modules'])
    if {x.strip() for x in text.split('CHECK\n')[1].split('PATH all max')[0].strip().splitlines()[1:]}!=const:
        raise ValueError('unexpected unconstrained pins')
    slack={}
    for block in text.split('PATH all ')[1:]:
        mode=block.splitlines()[0]
        slack[mode]=dict(slack_ns=float(re.search(r'([-\d.]+)\s+slack \(',block)[1]),
                         start=re.search(r'Startpoint: (\S+)',block)[1],
                         end=re.search(r'Endpoint: (\S+)',block)[1])
    slew=text.split('SLEW\n')[1].split('LOAD\n')[0].strip()
    ram={p:float(v) for p,v in re.findall(r'^RAM (\S+) (\S+)$',text,re.M) if p not in const}
    if set(ram)!=required or not all(0<=v<1000 for v in ram.values()):
        raise ValueError('incomplete RAM check')
    values={p:float(v) for p,v in re.findall(r'^LOAD (\S+) (\S+)$',text,re.M)}
    if len(items)!=len(values) or len(values)!=10240:
        raise ValueError('missing loads')
    _,drivers,_=libraries(lib,mem)
    caps=liberty_capacities(lib)
    grouped=defaultdict(list)
    violations=0
    err=0.
    for name,(pin,kind,port),edges in items:
        expected=factor*sum(e['c_ff'] for e,_ in edges)+max(
            sum(caps[k,p][d] for _,pins in edges for _,k,p in pins) for d in (0,1))
        act=values.pop(pin.replace(':','/'))
        err=max(err,abs(expected-act))
        violations+=int(act>drivers[kind,port])
        grouped[kind].append((act,drivers[kind,port]))
    if values or err>.001:
        raise ValueError(('wire vs STA',err))
    ok=min(slack[x]['slack_ns'] for x in ('max','min'))>=0 and not slew and max(ram.values())<=.227 and not violations
    return dict(wire_cap_factor=factor,paths=slack,unconstrained_constants=len(const),
                unconstrained_dynamic=0,ram_pins=len(ram),ram_slew_max_ns=round(max(ram.values()),7),
                ram_slew_over_227ps=sum(v>.227 for v in ram.values()),
                transition_violations=slew.count('(VIOLATED)'),verified_drivers=len(items),
                max_cap_error_fF=round(err,7),trunk_cap_violations=violations,
                loads={k:dict(count=len(v),max_fF=round(max(v)[0],5),limit_fF=v[0][1])
                       for k,v in grouped.items()},passes_screen=ok)


def finish(tree,info,lib,mem):
    items=list(fabric(tree,lib,mem))
    if digest(INPUT)!=info['control_fixed_sha256']:
        raise ValueError('control input changed, rerun')
    control=json.loads((OUT/'shared_control.json').read_text())
    case,=[item for item in control['cases'] if item['relay']==0]
    if (case['fixed_json_sha256']!=info['control_fixed_sha256'] or
            control['rtl_sha256']!=rtl_id() or digest(lib)!=LIB_SHA or
            digest(FAB/'fixed.v')!=info['netlist_sha256'] or
            digest(FAB/'fixed.json')!=info['fixed_sha256']):
        raise ValueError('stale control result or fabric inputs')
    result=dict(signoff=False,rtl_sha256=rtl_id(),lib_sha256=digest(lib),
                script_sha256=digest(Path(__file__)),macro_sha256=control['macro_sha256'],
                opensta=subprocess.check_output(['sta','-version'],text=True).strip(),
                yosys=subprocess.check_output(['yosys','-V'],text=True).strip(),
                method='Full hierarchy, activation trunk wire C only, ideal clocks, TT',
                period_ns=4.0,drive=DRIVE,spacing_um=528,implementation=info,
                screens=[parse(f,items,lib,mem) for f in (1,2)])
    write(OUT/'shared_fabric.json',result)
    return result


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--lib',type=Path,default=LIB)
    parser.add_argument('--memdir',type=Path,default=MEM)
    args=parser.parse_args()
    lib=args.lib.resolve()
    mem=args.memdir.resolve()
    if digest(lib)!=LIB_SHA:
        raise ValueError('unexpected standard cell library')
    tree,info=prepare(lib,mem)
    (FAB/'run.tcl').write_text(TCL)
    for factor in (1,2):
        (FAB/f'load{factor}.tcl').write_text(loads(tree,factor))
        execute(factor,lib,mem)
    print(json.dumps(finish(tree,info,lib,mem),indent=2))


if __name__=='__main__':
    main()
