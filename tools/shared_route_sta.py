"""SPEF timing of representative single-bit RAM-to-register activation trees."""
from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path
import re
import subprocess
from .shared_route import assign
from .shared_power import NAMES,load_buffers,load_leaf,LIB,MEMDIR
from .array_map import MACROS
from .projection_synth import LIB_SHA
from .array_rtl import ROOT

TARGET=ROOT/'build/shared/physical/sta'
TCL="""read_liberty $::env(ICK_LIB)
read_liberty $::env(ICK_MEM)
read_verilog netlist.v
link_design bus
create_clock -name core -period 4 [get_ports clk]
set_clock_uncertainty -setup 0.100 [get_clocks core]
set_clock_uncertainty -hold 0.030 [get_clocks core]
# Capture activation data on B. Feedback A and select timing are separate paths.
set_case_analysis 1 [get_ports s]
read_spef bus.spef
foreach mode {max min} {
    puts "BEGIN $mode"
    report_checks -path_delay $mode -group_count 1 -fields {capacitance slew} -digits 7
    report_checks -path_delay $mode -group_count 16 -endpoint_count 1 -format summary -digits 7 -no_line_splits
    puts "END $mode"
}
set corner [sta::cmd_corner]
foreach pin [get_pins -quiet {b*/Z ram/rd_out*}] {
    set net [$pin net]
    if {$net=="NULL"} {continue}
    set name [get_full_name $net]
    if {![regexp {^(root|b[0-9]+)$} $name]} {continue}
    set cap [expr {max([$net capacitance rise $corner max],[$net capacitance fall $corner max])}]
    set vertex [lindex [$pin vertices] 0]
    set slew [expr {max([lindex [$vertex slews rise] 1],[lindex [$vertex slews fall] 1])*1e9}]
    puts "LOAD $name [sta::capacitance_sta_ui $cap] $slew"
}
foreach pin [sta::pin_slew_limit_violations NULL max] {
    puts "VIOL [get_full_name $pin]"
}
puts "DONE"
"""


def netlist(tree,kind,buffer):
    width={'code':32,'scale':256}[kind]
    v=['module bus(clk,s);','input clk,s;',f'wire [{width-1}:1] unused;','wire root;',
       f'{NAMES[kind]} ram (.clk(clk),.rd_out({{unused,root}}));']
    for node,children in tree.items():
        for e in children:
            dst=e['dst']
            if dst.startswith('b'):
                v.append(f'wire {dst}; {buffer} {dst} (.A({node}),.Z({dst}));')
            else:
                v.append(f'wire {dst}_d,{dst}_q; MUX2_X1 {dst} (.S(s),.A({dst}_q),.B({node}),.Z({dst}_d)); '
                         f'DFF_X1 ff{dst} (.CK(clk),.D({dst}_d),.Q({dst}_q));')
    v.append('endmodule')
    return '\n'.join(v)+'\n'


def sink(name):
    return name+(':A' if name.startswith('b') else ':B')


def spef(tree,factor):
    lines=['*SPEF "IEEE 1481-1998"','*DESIGN "bus"','*DATE "2026-12-20"','*VENDOR "ick"',
           '*PROGRAM "shared_route_sta"','*VERSION "1"','*DESIGN_FLOW "PIN_CAP NONE"',
           '*DIVIDER /','*DELIMITER :','*BUS_DELIMITER [ ]','*T_UNIT 1 NS','*C_UNIT 1 FF',
           '*R_UNIT 1 OHM','*L_UNIT 1 HENRY']
    for node,children in tree.items():
        start='ram:rd_out[0]' if node=='root' else f'{node}:Z'
        total=factor*sum(ch['c_ff'] for ch in children)
        lines.extend([f'*D_NET {node} {total}','*CONN',f'*I {start} O'])
        for e in children:
            lines.append(f'*I {sink(e["dst"])} I')
        lines.extend(['*CAP',f'1 {start} {total/2}'])
        for i,e in enumerate(children,2):
            lines.append(f'{i} {sink(e["dst"])} {factor*e["c_ff"]/2}')
        lines.append('*RES')
        for i,e in enumerate(children,1):
            lines.append(f'{i} {start} {sink(e["dst"])} {factor*e["r_ohm"]}')
        lines.append('*END')
    return '\n'.join(lines)+'\n'


def analyze(log,n,tree,buf,mux_cap,factor):
    if (not log.strip().endswith('DONE') or re.search(r'(?m)^(Warning:|Error:)',log)):
        raise ValueError('unexpected STA diagnostics '+log[-500:])
    result={}
    for mode,name in [('max','setup'),('min','hold')]:
        part=log.split('BEGIN '+mode+'\n')[1].split('END '+mode)[0]
        lines=re.findall(r'(?m)^ram/rd_out\[0\]\s+\(\S+\)\s+ffq(\d+)/D\s+\(DFF_X1\)\s+([-\d.]+)\s*$',part)
        if len(lines)!=n or sorted(int(row) for row,_ in lines)!=list(range(n)):
            raise ValueError('incomplete or unrelated endpoint paths')
        worst=min(float(slack) for _,slack in lines)
        check=float(re.search(r'([-\d.]+)\s+slack \(',part)[1])
        if abs(worst-check)>1e-5:
            raise ValueError('summary mismatch')
        result[name+'_ns']=worst
        result[mode+'_arrival_ns']=float(re.search(r'([-\d.]+)\s+data arrival time',part)[1])
    loads={node:(float(cap),float(slew)) for node,cap,slew in
           re.findall(r'(?m)^LOAD (\S+) (\S+) (\S+)$',log)}
    if loads.keys()!=tree.keys():
        raise ValueError('unexpected or missing driven nets')
    over=[]
    slewbad=re.findall(r'(?m)^VIOL (\S+)$',log)
    for node,(cap,slew) in loads.items():
        expected=sum(factor*e['c_ff']+(buf.cin_fF if e['dst'].startswith('b') else mux_cap)
                     for e in tree[node])
        if abs(cap-expected)>1e-3:
            raise ValueError(f'{node} SPEF annotation mismatch {cap} {expected}')
        if node=='root' and slew>.227:
            slewbad.append('ram/rd_out[0]')
        if cap>(500 if node=='root' else buf.max_load_fF):
            over.append(node)
    result.update(annotated_nets=len(loads),peak_load_ff=max(v[0] for v in loads.values()),
                  peak_source_slew_ns=max(v[1] for v in loads.values()),
                  load_violations=sorted(over),slew_violations=sorted(set(slewbad)))
    result['passes']=not over and not slewbad and min(result['setup_ns'],result['hold_ns'])>=0
    return result


def check(n,bufname,spacing,kind,factor,tree,env,buf,mux_cap):
    folder=TARGET/f'n{n}_{bufname}_{spacing}_{kind}_{factor}'
    folder.mkdir(parents=True,exist_ok=True)
    netlist_text=netlist(tree,kind,bufname)
    spef_text=spef(tree,factor)
    for name,text in [('run.tcl',TCL),('netlist.v',netlist_text),('bus.spef',spef_text)]:
        (folder/name).write_text(text)
    run=subprocess.run(['sta','-no_init','-no_splash','-exit','run.tcl'],env=env,cwd=folder,
                       text=True,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,timeout=30)
    (folder/'sta.log').write_text(run.stdout)
    run.check_returncode()
    return dict(n=n,buffer=bufname,spacing_um=spacing,kind=kind,rc_scale=factor,
                netlist_sha256=sha256(netlist_text.encode()).hexdigest(),
                spef_sha256=sha256(spef_text.encode()).hexdigest(),
                **analyze(run.stdout,n,tree,buf,mux_cap,factor))


def report(lib,memdir):
    import os
    if sha256(lib.read_bytes()).hexdigest()!=LIB_SHA:
        raise ValueError('wrong standard-cell library')
    buffers=load_buffers(lib)
    leaf=load_leaf(lib)['mux_B_fF']
    files={}
    for name in NAMES.values():
        files[name]=sha256((memdir/(name+'.lib')).read_bytes()).hexdigest()
        if files[name]!=MACROS[name][1]:
            raise ValueError('wrong SRAM library '+name)
    cases=[]
    for n in (1,2,4,8):
        for strength in ([8] if n==1 else [1,2,4,8]):
            buffer='BUF_X'+str(strength)
            for spacing in ([320] if n<4 else [320,528]):
                tree=assign(n,'shared',buffer=buffer,spacing_um=spacing)['per_source_bit']
                for kind,model in NAMES.items():
                    env=dict(os.environ,ICK_LIB=str(lib),ICK_MEM=str(memdir/(model+'.lib')))
                    for factor in (1,2):
                        cases.append(check(n,buffer,spacing,kind,factor,tree,env,buffers[buffer],leaf))
    return dict(cases=cases,opensta=subprocess.check_output(['sta','-version'],text=True).strip(),
                cell_sha256=LIB_SHA,macro_sha256=files,
                source_sha256={f'tools/{name}.py':sha256((ROOT/'tools'/f'{name}.py').read_bytes()).hexdigest()
                               for name in ('shared_route','shared_route_sta','shared_power')},
                period_ns=4.0,uncertainty_ns=dict(setup=.1,hold=.03),representative_bit=True,
                conditions='M7/M5 estimated pi segments, ideal clock, MUX B capture, typical corner',
                full_netlist=False,extracted_after_routing=False,signoff=False)


if __name__=='__main__':
    ap=ArgumentParser(description=__doc__)
    ap.add_argument('--lib',type=Path,default=LIB)
    ap.add_argument('--memdir',type=Path,default=MEMDIR)
    args=ap.parse_args()
    data=report(args.lib.resolve(),args.memdir.resolve())
    out=ROOT/'results/shared_route_timing.json'
    out.write_text(json.dumps(data,indent=2,allow_nan=False)+'\n')
    print(len(data['cases']),'runs,',sum(c['passes'] for c in data['cases']),'passed')
