"""OpenROAD placement, clock tree and detailed routing of all nine A-store macros."""
import argparse
from collections import Counter
from . import compact_store as compact,edge_pdn
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
from .shared_common import ROOT,OUT,write,digest
from .edge_common import BUILD
from .edge_boundary import add_padding
from .array_map import LIB_SHA,MACROS
from .physical07 import FILES
from .physical07_road import RCX_SHA
from .compact_store import LIB,MEMDIR,WIDE

PHY=ROOT/'build/physical07'
TCL=ROOT/'constraints/edge_store.tcl'
MACRO_FILES={'fakeram45_128x256.lef':'1a62c3fc1ed7cb3e468478bb35e9bc3b72d3d518d6fb007c8c1efe21aa3fb042',
             'make_tracks.tcl':'8f8fbff8d8e0dfd232307058f6766973742e36f8f27bd1c717ea001e142cba99',
             'setRC.tcl':'521df813bf4da9d7400df33e3f680c9a328cc720830dbfca1188083741503fa5'}


def verify_inputs(args):
    src=ROOT/'build/compact/store/wide/mapped.json'
    ref=json.loads((OUT/'compact_store.json').read_text())
    wide,=[r for r in ref['cases'] if r['layout']=='wide']
    if digest(src)!=wide['mapped_sha256']:
        raise ValueError('stale compact memory netlist')
    for folder,checks in [(args.techdir,dict(FILES,**{'rcx_patterns.rules':RCX_SHA})),
                          (args.macrodir,MACRO_FILES),(args.memdir,{WIDE+'.lib':MACROS[WIDE][1]})]:
        for filename,h in checks.items():
            if digest(folder/filename)!=h:
                raise ValueError(filename)
    if digest(args.lib)!=LIB_SHA:
        raise ValueError('wrong timing corner')
    return src


CHECK=ROOT/'constraints/edge_store_check.tcl'


TRIM={'a_data':12,'a_scale':14,'a_epoch':10,'a_window':10,'a_count':11,
      'a_last':8,'a_ok':8,'a_seq':9,'a_valid':10,'allow_fill':9,'rst_n':8,'rd_en':9,'rd_addr':10}


def floorplan(tcl):
    # Keep every timing constraint, row pitch, bank spacing and power grid.
    for token,value in [('528 1260','464 1260'),('524 1255.8','460 1255.8'),
                        ('186.20','155.80'),('67.26','42.56'),('320.34','269.80')]:
        if tcl.count(token)!=1:
            raise ValueError('floorplan anchor '+token)
        tcl=tcl.replace(token,value)
    return tcl


def run(args):
    D=BUILD/args.variant
    src=verify_inputs(args)
    source=digest(src)
    D.mkdir(exist_ok=True,parents=True)
    padding=None
    if args.trim:
        src,padding=add_padding(src,D,args.lib,TRIM)
    elif args.padded:
        src,padding=add_padding(src,D,args.lib)
    ys=f'read_json "{src}"; hilomap -hicell LOGIC1_X1 Z -locell LOGIC0_X1 Z; write_verilog -noattr -noexpr -nodec -nohex store.v'
    if not args.check:
        subprocess.run(['yosys','-ql','hilomap.log','-p',ys],cwd=D,check=True,timeout=60)
    else:
        subprocess.run(['yosys','-ql','recheck.log','-p',ys.replace(' store.v',' check.v')],
                       cwd=D,check=True,timeout=60)
        if digest(D/'check.v')!=digest(D/'store.v'):
            raise ValueError('initial netlist does not match')
    if len(re.findall(r'^  LOGIC[01]_X1 ',(D/'store.v').read_text(),re.M))!=2308:
        raise ValueError('missing constant drivers')
    env=dict(os.environ,ICK_STAGE=args.check or 'place',ICK_PADDED=str(int(args.padded)),ICK_GLOBAL_ONLY=str(int(args.global_only)),
             ICK_LIB=str(args.lib.resolve()),ICK_MEMDIR=str(args.memdir.resolve()),
             TECHDIR=str(args.techdir.resolve()),MACRODIR=str(args.macrodir.resolve()))
    local=PHY/'local'
    exe=args.openroad.resolve()
    if exe.is_relative_to(local):
        env['LD_LIBRARY_PATH']=f'{local}/opt/or-tools/lib:{local}/usr/lib/x86_64-linux-gnu'
    version=subprocess.check_output([exe,'-version'],env=env,text=True).strip()
    script=TCL
    if args.trim:
        script=D/'trim.tcl'
        script.write_text(floorplan(TCL.read_text()))
    tcl=digest(script)
    log=D/'road.log'
    if args.check:
        return readback(D,args,version,env,exe,source,padding)
    with log.open('w') as f:
        res=subprocess.run([exe,'-threads','4','-no_init','-no_splash','-exit',str(script)],
                           stdout=f,stderr=subprocess.STDOUT,env=env,cwd=D,timeout=3600)
    s=log.read_text()
    marker='EDGE_STORE_GLOBAL' if args.global_only else 'EDGE_STORE_ROUTED'
    if res.returncode or marker not in s or digest(script)!=tcl or source!=digest(verify_inputs(args)):
        raise RuntimeError(s[-1400:])
    check_flow(s,padding)


def check_flow(s,padding):
    errors=re.findall(r'^\[ERROR.*$',s,re.M)
    limit='STORE_HOLD_LIMIT RSZ-0060' in s
    if (limit and padding) or errors!=(['[ERROR RSZ-0060] Max buffer count reached.'] if limit else []):
        raise ValueError(errors)
    return limit


def simulate(d,stage,ref):
    cells=compact.BUILD/'cells.v'
    data=compact.BUILD/'wide/a.hex'
    if digest(data)!=ref['stimulus_sha256'] or digest(cells)!=ref['cells_sha256']:
        raise ValueError('wrong mapped simulation sources')
    shutil.copyfile(data,d/'a.hex')
    (d/'monitor.vh').write_text(''.join(compact.monitor(False,True)))
    exe,env=compact.verilator()
    compact.run([exe,'--binary','--timing','-j','2','-Wno-fatal','-Wno-TIMESCALEMOD',
                 '-DGATE','-DICK_ARRAY_MACROS','--top-module',compact.TB.stem,
                 compact.SRAM,cells,stage+'.v',compact.TB],d,env,timeout=600)
    log=compact.run([d/'obj_dir/Vcompact_store_tb'],d,timeout=180)
    (d/(stage+'.sim.log')).write_text(log)
    result=compact.validate(log,'wide')
    if result!=next(a['activity'] for a in ref['cases'] if a['layout']=='wide'):
        raise ValueError('post-placement simulation differed')
    return result


def readback(d,args,version,env,exe,source,padding):
    stage=args.check
    routed=stage=='detailed'
    # Only use the portion up to global routing for the global experiment.
    original=(d/'road.log').read_text()
    flow=original[:list(re.finditer(r'^worst slack .*$',original,re.M))[1].end()]
    limit=check_flow(flow,padding)
    banks=re.findall(r'^BANK (\S+) (\S+) (\S+)$',flow,re.M)
    if len(banks)!=9 or len(set(name for name,_,_ in banks))!=9:
        raise ValueError('incomplete placement')
    sdc=re.search(r'^create_clock .*?^set_load 52[^\n]+',TCL.read_text(),re.S|re.M)[0]+'\n'
    (d/'boundary.sdc').write_text(sdc)
    log=d/(stage+'.log')
    with log.open('w') as f:
        res=subprocess.run([exe,'-threads','2','-no_init','-no_splash','-exit',str(CHECK)],
                           stdout=f,stderr=subprocess.STDOUT,env=env,cwd=d,timeout=240)
    s=log.read_text()
    if res.returncode or 'READBACK_OK' not in s or '[ERROR' in s or s.count('PSM-0040')!=2:
        raise ValueError(s[-1200:])
    paths=re.findall(r'^Path Type: (max|min)\s.*?^\s*(-?[\d.]+)\s+slack \(',s,re.S|re.M)
    if [p for p,v in paths]!=['max','min']:
        raise ValueError('missing setup or hold')
    violations={k:len(re.findall(r' +-\d+\.\d+ *$',v,re.M)) for k,v in re.findall(r'BEGIN (\w+)\n(.*?)END \1\n',s,re.S)}
    if len(violations)!=4:
        raise ValueError('missing electrical checks')
    deffile='routed.def' if routed else 'placed.def'
    audit=edge_pdn.audit(d/deffile,args.macrodir/'fakeram45_128x256.lef')
    post=(d/(stage+'.v')).read_text()
    pad_counts=Counter(re.findall(r'^ (\w+) delay_\w+ \(',post,re.M))
    if sum(pad_counts.values())!=(padding['count'] if padding else 0):
        raise ValueError('missing delay chain')
    extras={}
    outputs=['store.v','boundary.sdc',deffile,stage+'.v',stage+'.log',stage+'.sim.log']
    if routed:
        drc=(d/'store.drc').read_text()
        outputs+=['store.drc','store.spef']
        extras=dict(route_drc_empty=not drc.strip(),route_drc_count=drc.count('violation type:'),
                    extracted_nets=(d/'store.spef').read_text().count('*D_NET '))
        if not extras['extracted_nets']:
            raise ValueError('missing RC')
    else:
        outputs+=['store.guide','global.odb']
    ref=json.loads((OUT/'compact_store.json').read_text())
    sim=simulate(d,stage,ref)
    return dict(stage=stage,openroad=version,script_sha256=digest(Path(__file__)),
                tcl_sha256=digest(TCL),check_sha256=digest(CHECK),source_sha256=source,
                macros=len(banks),macro_files=MACRO_FILES,tech=FILES,lib_sha256=LIB_SHA,rcx_sha256=RCX_SHA,
                placement=banks,period_ns=4,die_um2=464*1260 if args.trim else 528*1260,padding=padding,boundary_cells=pad_counts,
                automatic_hold_buffer_limit_hit=limit,prior_hold_ns=float(re.search(r'(-?[\d.]+) +slack \(',flow)[1]),
                hold_buffers=sum(map(int,re.findall(r'Inserted (\d+) hold buffers',flow))),
                pdn_missing_via_warnings=flow.count('PDN-0110'),pg_connected_openroad=True,power_grid=audit,
                area_um2=int(re.search(r'Design area (\d+) u',s)[1]),
                setup_ns=float(paths[0][1]),hold_ns=float(paths[1][1]),violations=violations,
                simulator='Verilator',warnings=Counter(re.findall(r'^\[WARNING ([^\]]+)',s,re.M)),zero_delay_replay=sim,
                outputs={f:digest(d/f) for f in outputs},signoff=False,**extras)


if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--lib',type=Path,default=LIB)
    ap.add_argument('--memdir',type=Path,default=MEMDIR)
    ap.add_argument('--techdir',type=Path,default=PHY/'download')
    ap.add_argument('--macrodir',type=Path,default=ROOT/'build/shared/physical')
    ap.add_argument('--openroad',type=Path,default=Path(shutil.which('openroad') or PHY/'local/usr/bin/openroad'))
    ap.add_argument('--padded',action='store_true')
    ap.add_argument('--global-only',action='store_true')
    ap.add_argument('--check',choices=['global','detailed'],help='Independent readback and simulation')
    ap.add_argument('--trim',action='store_true')
    args=ap.parse_args()
    args.padded=args.padded or args.trim
    args.variant='trim' if args.trim else 'padded' if args.padded else 'store'
    result=run(args)
    if result:
        write(OUT/f'edge_{args.variant}_{args.check}.json',result)
        print(result['stage'],result['setup_ns'],result['hold_ns'],result['violations'])

