"""Pre-layout array STA with full pin coverage, loads and explicit constant checks."""
import argparse
from collections import Counter, defaultdict
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import re
import subprocess

from .array_map import MACROS
from .array_rtl import BUILD, ROOT, rtl_digest
from .projection_sta import digest
from .projection_synth import LIB_SHA

SDC=ROOT/'constraints/array.sdc'
TCL=ROOT/'constraints/array.tcl'
NET=BUILD/'mapped/netlist.v'
NS=1.e9


def prepare(net):
    # The 2.0.17 reader rejects a concatenation on the left of an assign.
    # Split only this known pair of one-bit assignments, preserving bit order.
    lhs="assign { tail_mask[4], tail_mask[0] } = { final_token[2], 1'b1 };"
    rhs="assign tail_mask[4] = final_token[2]; assign tail_mask[0] = 1'b1;"
    count=net.count(lhs)
    if count>1 or len(re.findall(r'(?m)^\s*assign\s*\{',net))!=count:
        raise ValueError('unexpected concatenated assignment')
    return net.replace(lhs,rhs),count


def inventory(net):
    # The output pins below have no timing launch point. Confirm their actual
    # constant drivers in this Verilog file, not merely a count in the STA log.
    ties={"assign a_fault = { 1'b0, \\activation_ram.a_fault [2:0] };":['a_fault[3]'],
          "assign w_fault = { 1'b0, \\weights_ram.w_fault [2:0] };":['w_fault[3]'],
          "assign fault[7:6] = 2'b00;":['fault[7]','fault[6]'],
          "assign out_mask[0] = 1'b1;":['out_mask[0]']}
    # read_json followed by write_verilog emits separate scalar assignments.
    if "assign a_fault[3] = 1'b0;" in net:
        ties={f"assign {pin} = 1'b{int(pin=='out_mask[0]')};":[pin]
              for pins in ties.values() for pin in pins}
    constants=set()
    for text,pins in ties.items():
        if net.count(text)!=1:
            raise ValueError('changed output tie '+text)
        constants.update(pins)
    macros={}
    for cell,name,body in re.findall(r'(?ms)^  (fakeram45_\w+) \\(\S+) +\(\n(.*?)^  \);',net):
        depth,width=map(int,cell.split('_')[1].split('x'))
        if f".w_mask_in({width}'b{'1'*width})" not in body or '.clk(clk)' not in body:
            raise ValueError('unexpected mask or clock '+name)
        constants.update(f'{name}/w_mask_in[{i}]' for i in range(width))
        macros[name]=(cell,width,depth.bit_length()-1)
    if Counter(t[0] for t in macros.values())!={k:n for k,(n,_) in MACROS.items()}:
        raise ValueError('unexpected macro instances')
    return constants,macros


def load_limits(libraries):
    limits={}
    for lib in libraries:
        text=lib.read_text()
        if not re.search(r'capacitive_load_unit\s*\(1,ff\)',text):
            raise ValueError('check capacitance units')
        for body in re.split(r'(?m)^\s*cell\s*\(',text)[1:]:
            cell=body.split(')')[0]
            for port in re.split(r'(?m)^\s*(?:pin|bus)\s*\(',body)[1:]:
                match=re.search(r'\bmax_capacitance\s*:\s*([0-9.]+)',port)
                if match:
                    limits[cell,port.split(')')[0]]=float(match[1])
    return limits


def breakdown(pins):
    if not pins:
        raise ValueError('empty path class')
    stats=dict(pins=len(pins))
    for key,i in [('setup',0),('hold',1)]:
        pin,v=min(pins.items(),key=lambda pair:(pair[1][i],pair[0]))
        stats[key]=dict(worst_ns=round(v[i],7),pin=pin,
                        violating_pins=sum(x[i]<0 for x in pins.values()))
    return stats


def section(log,name):
    pattern=rf'^{name}_BEGIN\n(.*?)^{name}_END$'
    m=re.search(pattern,log,re.M|re.S)
    if not m:
        raise ValueError('missing section '+name)
    return m[1].strip()


def verify_nodes(log,counts,constants,macros):
    groups=defaultdict(dict)
    memory=defaultdict(lambda:defaultdict(dict))
    untimed=set()
    for line in log.splitlines():
        if not line.startswith('NODE '):
            continue
        _,kind,pin,*raw=line.split()
        slacks=[float(x)*NS for x in raw]
        if len(slacks)!=4 or not all(math.isfinite(x) for x in slacks):
            raise ValueError('invalid graph slack '+line)
        # OpenSTA's unbounded sentinel is 1e30 seconds. Reject any partial
        # timing coverage, including a missing transition on a dynamic pin.
        if any(abs(x)>1e15 for x in slacks):
            if not all(x>1e15 for x in slacks):
                raise ValueError('incomplete rise/fall coverage '+line)
            untimed.add(pin)
            continue
        val=min(slacks[1::2]),min(slacks[::2])
        groups[kind][pin]=val
        if kind.startswith('ram_'):
            cell=macros[pin.split('/')[0]][0]
            memory[cell][kind][pin]=val
    expected=dict(inputs=1661,outputs=383,dff_d=counts['DFF_X1'],ram_read=2112,
                  ram_write=2112,ram_address=599,ram_we=61,ram_ce=61)
    if {k:len(v) for k,v in groups.items()}!=expected or untimed!=constants:
        raise ValueError('dynamic pin count or constant-driver mismatch')
    return groups,memory


def endpoint_checks(log,groups):
    ends={p:v for k,g in groups.items() if k not in ('inputs','ram_read') for p,v in g.items()}
    out={}
    for key,i,mode in [('setup',0,'max'),('hold',1,'min')]:
        paths=section(log,'PATHS_'+mode)
        rows=re.findall(r'^(\S+) \(\S+\)\s+(\S+) \(\S+\)\s+(-?[\d.]+)$',paths,re.M)
        if len(rows)!=len(ends) or {p for _,p,_ in rows}!=set(ends):
            raise ValueError('incomplete '+key+' endpoint report')
        if any(abs(float(x)-ends[p][i])>2e-5 for _,p,x in rows):
            raise ValueError('graph and report disagree on '+key)
        # OpenSTA 2.0.17 can print the endpoint's cell type in both columns.
        # Use full pin names for identity, independently of that label.
        start,end,slack=min(rows,key=lambda r:float(r[2]))
        negative=[v[i] for v in ends.values() if v[i]<0]
        out[key]=dict(slack_ns=float(slack),met=not negative,start=start,end=end,
                      endpoints=len(ends),violating_endpoints=len(negative),
                      endpoint_tns_ns=round(sum(negative),6))
    out['tns_ns']=float(re.search(r'^tns (-?[.\d]+)',log,re.M)[1])
    return out


def electrical(log,limits,counts):
    slews=section(log,'SLEW')
    names={p:n for p,n in re.findall(r'^SLEW_NET (\S+) (\S+)$',log,re.M)}
    matches=re.findall(r'^(\S+)\s+([.\d]+)\s+([.\d]+)\s+(-?[.\d]+) \(VIOLATED\)$',slews,re.M)
    if {p for p,*_ in matches}!=set(names) or (slews and not matches):
        raise ValueError('slew report does not match violating pin list')
    by_net=defaultdict(list)
    for pin,limit,value,slack in matches:
        by_net[names[pin]].append(dict(pin=pin,limit_ns=float(limit),actual_ns=float(value),
                                        slack_ns=float(slack)))
    bad=[]
    drivers={}
    seen=0
    for line in log.splitlines():
        if not line.startswith('LOAD '):
            continue
        _,pin,cell,net,cap=line.split()
        port=pin.rsplit('/',1)[1].split('[')[0]
        limit=limits[cell,port]
        actual=float(cap)
        if not 0<=actual<1e8:
            raise ValueError('unexpected load '+line)
        seen+=1
        if net in by_net or actual>limit:
            row=dict(net=net,driver=pin,cell=cell,limit_fF=limit,load_fF=round(actual,6))
            drivers[net]=row
            if actual>limit:
                bad.append(row)
    n_open=len(re.findall(r'^OPEN ',log,re.M))
    expected=sum(counts.values())+counts['DFF_X1']-sum(n for n,_ in MACROS.values())+2112
    if seen+n_open!=expected:
        raise ValueError('incomplete driver coverage')
    slew_nets=[]
    for net,violators in by_net.items():
        worst=min(violators,key=lambda v:v['slack_ns'])
        slew_nets.append(dict(**drivers[net],pins=len(violators),worst=worst))
    pulse=section(log,'PULSE')
    period=re.search(r'^(\S+/clk)\s+([.\d]+)\s+([.\d]+)\s+(-?[.\d]+) \((\w+)\)',log,re.M)
    if not period:
        raise ValueError('missing macro minimum period check')
    return dict(slew_report_empty=not slews,slew_violating_pins=len(matches),
                slew_violating_nets=len(by_net),slew_nets=slew_nets,
                max_capacitance=dict(checked=seen,unconnected=n_open,
                                     violations=len(bad),drivers=bad),
                min_period=dict(pin=period[1],required_ns=float(period[3]),
                                slack_ns=float(period[4]),met=period[5]=='MET'),
                min_pulse_width_report=pulse or None)


def ram_slews(log,groups):
    """Compare actual SRAM port transitions with the common Liberty default.

    Unlike report_check_types, explicitly enumerate every individual bus bit.
    The library identities and the common limit are checked before simulation.
    """
    reported={p for p in re.findall(r'^SLEW_NET (\S+) ',log,re.M)}
    observed=defaultdict(dict)
    for kind,pin,value in re.findall(r'^RAM_SLEW (\S+) (\S+) (\S+)$',log,re.M):
        ns=float(value)
        if not 0<=ns<1.e3:
            raise ValueError('invalid macro slew '+pin)
        observed[kind][pin]=ns
    result={}
    for kind,group in groups.items():
        if not kind.startswith('ram_'):
            continue
        values=observed[kind]
        if set(values)!=set(group):
            raise ValueError('missing macro slew '+kind)
        pin=max(sorted(values),key=values.get)
        bad={p for p,t in values.items() if t>0.227}
        result[kind]=dict(checked=len(values),worst_pin=pin,worst_ns=round(values[pin],7),
                          over_default=len(bad),absent_from_native_violations=len(bad-reported))
    return dict(limit_ns=0.227,signals=result)


def parse(log,counts,constants,macros,limits):
    if not log.strip().endswith('DONE') or 'PORTS 1662 1661 388' not in log.splitlines():
        raise ValueError('incomplete run or unexpected ports')
    diagnostics=re.findall(r'(?im)^\s*((?:error|warning)\b[^\n]*)',log)
    expected=f'Warning: There are {len(constants)} unconstrained endpoints.'
    listed=section(log,'CHECK').splitlines()
    if diagnostics!=[expected] or {p.strip() for p in listed[1:]}!=constants:
        raise ValueError('unverified diagnostics or endpoints '+str(diagnostics[:8]))
    groups,memory=verify_nodes(log,counts,constants,macros)
    results=endpoint_checks(log,groups)
    results.update(electrical(log,limits,counts))
    results.update(diagnostics=diagnostics,dynamic_unconstrained=0,
                   macro_transition_audit=ram_slews(log,groups),
                   by_pin_group={k:breakdown(v) for k,v in groups.items()},
                   ram_by_type={c:{k:breakdown(v) for k,v in d.items()} for c,d in memory.items()})
    results['passes_screen']=(results['setup']['met'] and results['hold']['met']
                              and results['slew_report_empty'] and results['min_period']['met']
                              and not any(g['over_default'] for g in results['macro_transition_audit']['signals'].values())
                              and not results['max_capacitance']['violations']
                              and 'VIOLATED' not in (results['min_pulse_width_report'] or ''))
    return results


def timing(lib,memdir,*,netlist=NET,mapped=None):
    if mapped is None:
        mapped=json.loads((ROOT/'results/array_mapped.json').read_text())
    if (digest(lib)!=LIB_SHA or digest(netlist)!=mapped['netlist_sha256'] or
        rtl_digest()!=mapped['rtl_sha256'] or mapped['liberty_sha256']!=LIB_SHA):
        raise ValueError('stale mapped design or wrong standard-cell library')
    files=[lib]
    for name,(count,expected) in MACROS.items():
        f=memdir/(name+'.lib')
        if (digest(f)!=expected or mapped['models'][name]['sha256']!=expected or
            mapped['cell_counts'][name]!=count):
            raise ValueError('unexpected memory model '+name)
        if re.findall(r'\b(?:default_)?max_transition\s*:\s*([.0-9]+)',f.read_text())!=['0.227']:
            raise ValueError('check SRAM slew constraints for '+name)
        files.append(f)
    limits=load_limits(files)
    net,count=prepare(netlist.read_text())
    constants,macros=inventory(net)
    runs=[]
    for period in (4.0,1.0):
        env=dict(os.environ,ICK_LIB=str(lib.resolve()),ICK_MEMDIR=str(memdir.resolve()),
                 ICK_PERIOD=str(period),ICK_SDC=str(SDC))
        job=subprocess.run(['sta','-no_init','-no_splash','-exit',TCL],cwd=netlist.parent,
                           env=env,text=True,input=net,stdout=subprocess.PIPE,
                           stderr=subprocess.STDOUT,timeout=180)
        if job.returncode or 'Error:' in job.stdout:
            raise RuntimeError('STA failed '+str(re.findall(r'(?m)^Error:.*',job.stdout)[:8]))
        run=parse(job.stdout,mapped['cell_counts'],constants,macros,limits)
        runs.append(dict(period_ns=period,**run))
        print(period,run['setup'],run['hold'],'slew',run['slew_violating_pins'],
              'max_cap',run['max_capacitance']['violations'],'passes_screen',run['passes_screen'])
    if rtl_digest()!=mapped['rtl_sha256'] or digest(netlist)!=mapped['netlist_sha256']:
        raise ValueError('inputs changed during timing')
    return dict(opensta=subprocess.check_output(['sta','-version'],text=True).strip(),
                netlist_sha256=mapped['netlist_sha256'],rtl_sha256=mapped['rtl_sha256'],
                normalized_sha256=sha256(net.encode()).hexdigest(),split_tail_mask_assignments=count,
                sdc_sha256=digest(SDC),tcl_sha256=digest(TCL),liberty_sha256=LIB_SHA,
                macro_sha256={k:v[1] for k,v in MACROS.items()},
                conditions='typical, 1.10 V, 25 C, ideal clock, default 5K_hvratio_1_1 wire load, no SPEF',
                non_clock_inputs=1661,outputs=388,macros=len(macros),
                constant_endpoints=dict(mask_bits=2112,outputs=sorted(p for p in constants if '/' not in p)),
                runs=runs,production_sram=False,signoff=False)


if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--lib',type=Path,default=ROOT/'build/pe/deps/verified.lib')
    ap.add_argument('--memdir',type=Path,default=BUILD/'lib')
    args=ap.parse_args()
    result=timing(args.lib,args.memdir)
    (ROOT/'results/array_timing.json').write_text(json.dumps(result,indent=2,allow_nan=False)+'\n')
