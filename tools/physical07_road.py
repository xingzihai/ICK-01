"""Place, route and extract an activation launch tile. Read back the long slice."""
from collections import Counter
from pathlib import Path
import argparse
import json
import os
import re
import shutil
import subprocess
from .physical07 import BUILD,ROOT,ROOTS,LIB,Layout,TCL,FILES,LIB_SHA,pin_loads,ROW,verilog,digest,write
from .physical07_verify import audit_def

ROAD=ROOT/'constraints/physical07_road.tcl'
STA=ROOT/'constraints/physical07_tile_sta.tcl'
RULES='rcx_patterns.rules'
RCX_SHA='2f65fafbe2c704b378563c53a680b93cef080c2799997019d43df7d1e5a563e9'


def tile(d):
    # Reuse exactly the launch-stage cells and their original pin mappings.
    d.cells={key:v for key,v in d.cells.items()
             if not key.startswith('u_') or key.startswith(('u_b0_','u_b3_'))}
    d.ports={k:v for k,v in d.ports.items() if v[0]=='INPUT'}
    for name in ('b0','b3'):
        for i in range(16): d.ports[f'{name}_{i}']=('OUTPUT',None)
    d.netpins={n:{p:t for p,t in pins.items() if p in d.ports or p.split(':')[0] in d.cells}
               for n,pins in d.netpins.items() if n in d.ports or n in ('d0','d1','en0','en1','r0','r1')}
    for n in d.ports: d.netpins[n][n]=None
    if len(d.cells)!=38 or len(d.netpins)!=63: raise ValueError('invalid launch tile')
    (BUILD/'tile.v').write_text(verilog(d).replace('module slice07(','module tile('))
    return d


def launch(cmd,env,name):
    run=subprocess.run(cmd,env=env,cwd=BUILD,timeout=360,text=True,
                       stdout=subprocess.PIPE,stderr=subprocess.STDOUT)
    (BUILD/name).write_text(run.stdout)
    if run.returncode or re.search(r'(?m)^(Error:|\[ERROR)',run.stdout):
        raise RuntimeError(f'failed {name}\n'+run.stdout[-1100:])
    return run.stdout


def extracted(path):
    text=path.read_text()
    mapping=dict(re.findall(r'(?m)^(\*\d+)\s+([^\s]+)\s*$',text.split('*D_NET')[0]))
    unit,=re.findall(r'(?m)^\*C_UNIT\s+1\s+(\w+)',text)
    scale={'FF':1,'PF':1000}[unit.upper()]
    totals={}
    ground=coupled=0.
    count=Counter()
    for block in text.split('*D_NET ')[1:]:
        n,value=block.splitlines()[0].split()
        n=mapping.get(n,n)
        if n in totals: raise ValueError('repeated SPEF net')
        totals[n]=float(value)*scale
        lines=block.split('*END')[0]
        if '*RES' in lines: count['resistors']+=len(lines.split('*RES')[1].strip().splitlines())
        if '*CAP' in lines:
            for line in lines.split('*CAP')[1].split('*RES')[0].strip().splitlines():
                fields=line.split()
                if len(fields)==4:
                    count['coupling_entries']+=1
                    if n.startswith(('a_','b')): coupled+=float(fields[-1])*scale
                elif len(fields)==3:
                    count['ground_caps']+=1
                    if n.startswith(('a_','b')): ground+=float(fields[-1])*scale
                elif fields: raise ValueError('unrecognized SPEF capacitance')
    count['data_ground_fF_per_bit']=round(ground/16,6)
    count['data_coupled_fF_per_bit']=round(coupled/16,6)
    return totals,dict(count)


def output_loads(text):
    """Explicitly attach downstream capacitance at each routed output port.

    With set_load at an output port, OpenSTA 2.0.17 replaces that net's
    extracted load. Keep the untouched RCX network and write a separate copy.
    """
    if '*C_UNIT 1 PF' not in text: raise ValueError('unexpected SPEF capacitance units')
    blocks=text.split('*D_NET ')
    updated=set()
    for i,b in enumerate(blocks[1:],1):
        output=re.search(r'(?m)^\*P (b[03]_\d+) O$',b)
        if not output: continue
        pin=output[1]
        load=.0665 if pin.startswith('b0_') else .029
        name,c=b.splitlines()[0].split()
        b=name+' '+format(float(c)+load,'.12g')+'\n'+b.split('\n',1)[1]
        b,k=re.subn(r'(?m)^(\d+ '+pin+r' )([0-9.eE+-]+)$',
                    lambda m:m[1]+format(float(m[2])+load,'.12g'),b)
        if k!=1 or pin in updated: raise ValueError('missing or repeated terminal load')
        blocks[i]=b
        updated.add(pin)
    if len(updated)!=32: raise ValueError('incomplete launch outputs')
    (BUILD/'tile_rcx_loaded.spef').write_text('*D_NET '.join(blocks))


def timing(d,job,env,wire_caps):
    src=STA if job=='tile' else TCL
    log=launch(['sta','-no_init','-no_splash','-exit',str(src)],env,f'{job}_rcx_sta.log')
    if not log.startswith('CHECK\nPATH ') or not log.strip().endswith('DONE') or 'Warning:' in log:
        raise ValueError('STA annotation warnings or unconstrained paths '+log[:220])
    timing={}
    for block in log.split('LOADS\n')[0].split('PATH ')[1:]:
        role,mode=block.splitlines()[0].split()
        rows=re.findall(r'^(\S+) \(\S+\)\s+(\S+) \(\S+\)\s+([-\d.]+)$',block.split('SUMMARY\n')[1],re.M)
        expected={f'ff{i}/D' for i in range(2)} if role=='mask' else {p for p,v in d.ports.items() if v[0]=='OUTPUT'}
        if len(rows)!=len(expected) or {r[1] for r in rows}!=expected:
            raise ValueError('missing extracted endpoints')
        for start,end,_ in rows:
            if role=='mask':
                ok=int(start.split('_')[1])//4==int(end[2])
            elif role=='enable':
                wing=int(end[1])//(3 if job=='tile' else 4)
                ok=int(start[2])==wing
            else:
                ok=start[1:]==end[2:]
            if not ok: raise ValueError(('wrong startpoint',role,start,end))
        timing[role+'_'+mode]=dict(endpoints=len(rows),start=rows[0][0],end=rows[0][1],
                                   slack_ns=min(float(v) for _,_,v in rows),
                                   arrival_ns=float(re.search(r'([-\d.]+)\s+data arrival time',block)[1]))
    if len(timing)!=6: raise ValueError('incomplete check')
    loads={p:float(v) for p,v in re.findall(r'^LOAD (\S+) (\S+)',log,re.M)}
    if set(loads)!=set(d.netpins): raise ValueError('incomplete extracted load check')
    caps,limits=pin_loads(Path(env['ICK_LIB']))
    violations=[]
    err={}
    for net,pins in d.netpins.items():
        sinks=[]
        for pin in pins:
            if ':' not in pin: continue
            inst,p=pin.split(':')
            key=d.cells[inst][0],p
            if p in ('Z','ZN','Q'):
                if loads[net]>limits[key]: violations.append(net)
            else: sinks.append(caps[key])
        load=wire_caps.get(net,0)+max(sum(c[i] for c in sinks) for i in range(2))
        if net in d.ports and d.ports[net][0]=='OUTPUT':
            load+=3.898 if job=='long' else (66.5 if net.startswith('b0_') else 29.)
        err[net]=round(abs(load-loads[net]),6)
    if max(err.values())>0.001: raise ValueError(('SPEF load discrepancy',max(err.values())))
    return dict(paths=timing,cap_violations=len(violations),slew_violations=log.count('VIOL '),loads_checked=len(loads),
                max_load_fF={prefix:round(max(v for p,v in loads.items() if p.startswith(prefix)),6)
                             for prefix in ('a_','b','en')},
                max_load_error_fF=max(err.values()),worst_load_difference=max(err,key=err.get))


def run(job,road,lib,techdir,env):
    d=Layout(techdir).assemble()
    if job=='tile': d=tile(d)
    else:
        base=json.loads((ROOTS/'physical07.json').read_text())
        if digest(BUILD/'slice.def')!=base['def_sha256'] or digest(BUILD/'slice.v')!=base['verilog_sha256']:
            raise ValueError('regenerate the full-length slice first')
    env=dict(env,ICK_JOB=job,ICK_SPEF=f'{job}_rcx.spef')
    log=launch([road,'-threads','1','-no_init','-no_splash','-exit',str(ROAD)],env,job+'_road.log')
    if f'PHYSICAL07_COMPLETE {job}' not in log: raise ValueError('incomplete P&R')
    routed=BUILD/f'{job}_routed.def'
    geometry=audit_def(d,routed.read_text())
    spef=BUILD/f'{job}_rcx.spef'
    raw=BUILD/f'{job}_raw.spef'
    # OpenRCX embeds the wall clock, which is irrelevant for graph reproducibility.
    text,changed=re.subn(r'(?m)^\*DATE ".*?"$', '*DATE "unspecified"',raw.read_text())
    if changed!=1: raise ValueError('missing extraction timestamp')
    tmp=spef.with_suffix('.new')
    tmp.write_text(text)
    tmp.replace(spef)
    totals,counts=extracted(spef)
    if job=='tile': output_loads(text)
    missing=set(d.netpins)-set(totals)
    if set(totals)!=set(d.netpins):
        raise ValueError(('unmatched SPEF nets',len(totals),sorted(missing)[:8]))
    count,=re.findall(r'RCX-0045\] Extract \d+ nets, \d+ rsegs, \d+ caps, (\d+) ccs',log)
    counts['coupling_pairs']=int(count)
    if counts['coupling_entries']!=2*int(count): raise ValueError('SPEF coupling multiplicity')
    cell_area=sum(d.macros[c[0]][0]*ROW for c in d.cells.values())/1e6
    report=dict(cells=len(d.cells),audit=geometry,cell_area_um2=cell_area,nets=len(d.netpins),extracted_nets=len(totals),
                skipped_output_vias=len(missing),extracted=counts,def_sha256=digest(routed),
                spef_sha256=digest(spef),diagnostics=re.findall(r'(?m)^\[WARNING.*$',log),
                timing=timing(d,job,env,totals))
    if job=='tile':
        drc=(BUILD/'tile.drc').read_text()
        if drc.strip(): raise ValueError('nonempty route DRC report')
        report['routing_violations']=0
        report['core_area_um2']=304.304
        report['loaded_spef_sha256']=digest(BUILD/'tile_rcx_loaded.spef')
    else:
        report['data_wire_fF_per_bit']=round(sum(v for n,v in totals.items() if n.startswith(('a_','b')))/16,6)
    if (report['timing']['cap_violations'] or report['timing']['slew_violations'] or
            any(s['slack_ns']<0 for s in report['timing']['paths'].values())):
        raise ValueError('extracted timing violations')
    return report


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--openroad',type=Path,default=Path(shutil.which('openroad') or BUILD/'local/usr/bin/openroad'))
    parser.add_argument('--lib',type=Path,default=LIB)
    parser.add_argument('--techdir',type=Path,default=BUILD/'download')
    args=parser.parse_args()
    lib,techdir=args.lib.resolve(),args.techdir.resolve()
    road=str(args.openroad.resolve())
    if (digest(lib)!=LIB_SHA or any(digest(techdir/n)!=v for n,v in FILES.items()) or
            digest(techdir/RULES)!=RCX_SHA): raise ValueError('unexpected collateral')
    env=dict(os.environ,TECHDIR=str(techdir),ICK_LIB=str(lib))
    local=BUILD/'local'
    if Path(road).is_relative_to(local):
        env['LD_LIBRARY_PATH']=':'.join(map(str,[local/'opt/or-tools/lib',local/'usr/lib/x86_64-linux-gnu']))
    version=subprocess.check_output([road,'-version'],env=env,text=True).strip()
    report=dict(signoff=False,openroad=version,
                verifier_sha256=digest(Path(__file__).with_name('physical07_verify.py')),
                layout_sha256=digest(Path(__file__).with_name('physical07.py')),
                script_sha256=digest(Path(__file__)),tcl_sha256=digest(ROAD),
                tile_sta_sha256=digest(STA),long_sta_sha256=digest(TCL),rcx_sha256=RCX_SHA,
                lef_sha256=FILES,lib_sha256=digest(lib),
                opensta=subprocess.check_output(['sta','-version'],text=True).strip())
    for job in ('tile','long'): report[job]=run(job,road,lib,techdir,env)
    write(ROOTS/'physical07_road.json',report)
    print(json.dumps(report,indent=2))


if __name__=='__main__':
    main()
