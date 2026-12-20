"""Run or audit the hierarchical SG13G2 experiment. No technology files in the evidence ZIP."""
import argparse
from hashlib import sha256
from collections import Counter
import json
import os
from pathlib import Path
import re
import shutil
import subprocess

from .shared_common import ROOT,OUT,digest,write
from .silicon_abstract import abstract
from .silicon_map import BUILD,SC,SR
from .silicon_pdk import check,LOCK
from .silicon_capacity import require
from .silicon_links import compare,exceptions

CON=ROOT/'constraints'
PVT=('typ','slow','fast')
STAGES=('pe','abstract','floor','place','models','pg','placed','initial','initial_sta','local','local_place','local_route','local_sta','local_pg','paths.initial.typ','paths.local.typ',
        'refined','refined_sta','paths.refined.typ','paths.refined.slow','paths.refined.fast')
LOCAL=ROOT/'build/physical07/local'
FLOW=OUT/'silicon_flow.json'


def run(road,step):
    check()
    env=dict(os.environ,SC=str(SC),SR=str(SR),PDK8=str(BUILD/'pdk'),T8=str(BUILD),CON8=str(CON))
    env.pop('MAKE_LIB',None)
    env.pop('LOCAL_ROUTING',None)
    road=road.resolve()
    if road.is_relative_to(LOCAL):
        env['LD_LIBRARY_PATH']=str(LOCAL/'opt/or-tools/lib')+':'+str(LOCAL/'usr/lib/x86_64-linux-gnu')

    def launch(part,script,name=None,threads=4,**kwargs):
        directory=BUILD/part
        directory.mkdir(exist_ok=True)
        f=directory/((name or script)+'.log')
        print('OpenROAD',part,f.name,flush=True)
        with f.open('w') as log:
            p=subprocess.run([road,'-threads',str(threads),'-no_splash','-no_init','-exit',
                              CON/('silicon_'+script+'.tcl')],env={**env,**kwargs},cwd=directory,
                             stdout=log,stderr=subprocess.STDOUT)
        if p.returncode:
            raise RuntimeError(str(f)+'\n'+f.read_text()[-1200:])

    def screen(part,stage,**kwargs):
        for corner in PVT:
            launch(part,'pvt',stage+'_'+corner,2,PART=part,CORNER=corner,STAGE=stage,**kwargs)

    for task in STAGES if step=='all' else (step,):
        if task=='pe': launch('pe','pe')
        elif task=='abstract': abstract()
        elif task=='models': screen('pe','global',MAKE_LIB='1')
        elif task in ('pg','local_pg'):
            for rail in ('VDD','VSS'):
                launch('fabric' if task=='pg' else 'local','pg',rail,2,RAIL=rail)
        elif task=='placed': screen('fabric','placed')
        elif task=='corners': screen('fabric','global')
        elif task=='refined': launch('refined','refined')
        elif task=='refined_sta': screen('refined','global')
        elif task=='initial': launch('initial','initial')
        elif task=='initial_sta': screen('initial','global')
        elif task=='local':
            (BUILD/'local').mkdir(exist_ok=True)
            for item in ('netlist.v','partition.lef'):
                shutil.copyfile(BUILD/'fabric'/item,BUILD/'local'/item)
            launch('local','local')
        elif task=='local_place': launch('local','place')
        elif task=='local_route': launch('local','initial',LOCAL_ROUTING='1')
        elif task=='local_sta': screen('local','global')
        elif task.startswith('paths.'):
            _,variant,corner=task.split('.')
            launch(variant,'paths','paths_'+corner,2,CORNER=corner)
        elif task=='detail': launch('pe','detail')
        elif task=='extracted': screen('pe','detailed')
        else: launch('fabric',task)


def field(pattern,text,f=int):
    match=re.search(pattern,text,re.M)
    require(match is not None,'missing '+pattern)
    return f(match[1])


def timing(part,stage,corner,static):
    log=(BUILD/part/(stage+'_'+corner+'.log')).read_text()
    require(log.rstrip().endswith(f'SCREEN_DONE {part} {stage} {corner}'),'incomplete STA')
    blocks=dict(re.findall(r'^BEGIN (\w+)\n(.*?)^END \1$',log,re.M|re.S))
    unconstrained=exceptions(blocks.pop('UNCONSTRAINED'),static)
    require(set(blocks)=={'min_delay','max_delay','min_pulse_width','min_period','max_slew',
            'max_capacitance','clock_gating_setup','clock_gating_hold'},'missing path class')
    counts={}
    for key,body in blocks.items():
        counts[key]=len(re.findall(r'\s-?\d+\.\d+ *(?:\(VIOLATED\))? *$',body,re.M))
    paths={}
    for kind,body in zip(('setup','hold'),log.split('Startpoint: ')[1:],strict=True):
        paths[kind]=dict(start=body.split()[0],end=field(r'^Endpoint: (\S+)',body,str),
            slack_ns=field(r'^ *(-?[\d.]+) +slack \(',body,float),
            buffer_steps=len(re.findall(r'\(sg13g2_buf_\d+\)',body)))
    return dict(period_ns=10,paths=paths,setup_tns_ns=field(r'^tns ([-.\d]+)',log,float),
                setup_skew_ns=field(r'^([-.\d]+) setup skew',log,float),
                hold_skew_ns=field(r'^([-.\d]+) hold skew',log,float),
                violations=counts,unconstrained=unconstrained)


def routing(log):
    congestion={}
    for layer,cap,used,pct,h,v,n in re.findall(
            r'^(Metal\d+|Total)\s+(\d+)\s+(\d+)\s+([\d.]+)%\s+(\d+) */ *(\d+) */ *(\d+)',log,re.M):
        congestion[layer]=dict(resources=int(cap),usage=int(used),utilization_pct=float(pct),
                               max_h=int(h),max_v=int(v),overflow=int(n))
    require(len(congestion)==6 and sum(x['overflow'] for k,x in congestion.items() if k!='Total')
            ==congestion['Total']['overflow'],'incomplete route')
    return dict(macros=field(r'Macros: (\d+)',log),wire_um=field(r'Total wirelength: (\d+) um',log),
                via_count=field(r'Final number of vias: (\d+)',log),
                routed_nets=field(r'Routed nets: (\d+)',log),layers=congestion)


def sources():
    files=[Path(__file__),LOCK,OUT/'silicon_map.json',ROOT/'tools/silicon_abstract.py',ROOT/'tools/silicon_links.py']
    files.extend(CON/('silicon_'+name+'.tcl') for name in (
        'pe','detail','common','floor','local','pins','place','pg','empty','route','initial','refined','paths','pvt'))
    return {str(path.relative_to(ROOT)):digest(path) for path in files}


def coverage(directory,stage,static):
    return {corner:timing(directory,stage,corner,static) for corner in PVT}


def connected(directory):
    for net in ('VDD','VSS'):
        log=(BUILD/directory/(net+'.log')).read_text()
        require(f'All shapes on net {net} are connected.' in log and
                log.rstrip().endswith('CONNECTED '+net),'power grid '+net)
    return True


def gr(part,name,static):
    log=(BUILD/part/(name+'.log')).read_text()
    require('FABRIC_GR_DONE' in log,'missing route '+part)
    return dict(routing=routing(log),pvt=coverage(part,'global',static))


def placement(part):
    path=BUILD/part
    log=(path/'place.log').read_text()
    floor=(path/('local.log' if part=='local' else 'floor.log')).read_text()
    require('FLOOR_DONE' in floor and 'FABRIC_PLACED' in log,'placement')
    width,height=map(int,re.search(r'DIEAREA \( 0 0 \) \( (\d+) (\d+) \)',(path/'placed.def').read_text()).groups())
    require(floor.count('MACRO ')==116 and 'Number of I/O w/o sink    0' in floor,'blocks')
    return dict(area_with_partitions_um2=int(re.findall(r'Design area (\d+) u',log)[-1]),
                io=field(r'Number of I/O\s+(\d+)',floor),
                width_um=width/1000,height_um=height/1000,die_mm2=width*height/1e12,
                pdn_warnings=floor.count('PDN-0110'),grid_connected=connected(part),
                design_buffers=field(r'RSZ-0038\] Inserted (\d+) buffers',log),
                cts_roots=field(r'TritonCTS found (\d+) clock nets',log))


def boundaries(part,corner):
    text=(BUILD/part/f'paths_{corner}.log').read_text()
    require('MEMBERS 20 80 16 16 1688' in text and text.rstrip().endswith('PATHS_DONE'),'STA path sources')
    result={}
    for name,kind,body in re.findall(r'^CHECK (\w+) (max|min)\n(.*?)^FINISHED',text,re.M|re.S):
        p=result.setdefault(name,{})
        p['setup' if kind=='max' else 'hold']=dict(
            start=field(r'^Startpoint: (\S+)',body,str),end=field(r'^Endpoint: (\S+)',body,str),
            slack_ns=field(r'^ *(-?[\d.]+) +slack \(',body,float),
            buffer_steps=len(re.findall(r'\(sg13g2_buf_\d+\)',body)))
        if name=='gate':
            require('gating-check end-point' in body,'clock gate arc not timed')
    require(len(result)==7 and all(len(v)==2 for v in result.values()),'missing path')
    return result


def files(refined,detail):
    pe='pe.log netlist.v map.ys mapped.json floor.def placed.def global.def pe.guide post.v abstract.lef'
    for name in pe.split():
        yield 'pe/'+name
    for corner in PVT:
        yield f'pe/pe_{corner}.lib'
        yield f'pe/global_{corner}.log'
        yield f'fabric/placed_{corner}.log'
    for name in ('map.ys','io.sv','cells.v','mapped.json'):
        yield 'fabric/'+name
    for part in ('fabric','local'):
        for n in ('VDD.log','VSS.log','placed.def','placed.v','place.log','netlist.v','partition.lef',
                  'floor.def','local.log' if part=='local' else 'floor.log'):
            yield part+'/'+n
    for dr in ('initial','local')+(('refined',) if refined else ()):
        for name in ('refined.log' if dr=='refined' else 'initial.log','global.def','fabric.guide',
                     'overflow.rpt','paths_typ.log',*(f'global_{c}.log' for c in PVT)):
            yield dr+'/'+name
    if refined:
        for corner in ('slow','fast'):
            yield f'refined/paths_{corner}.log'
    if detail:
        for name in ('detail.log','pe.drc','detailed.v','detailed.def','pe.spef',
                     *(f'detailed_{c}.log' for c in PVT)):
            yield 'pe/'+name


def summarize(refined=True,detail=False):
    outputs={name:digest(BUILD/name) for name in files(refined,detail)}
    mapping=json.loads((OUT/'silicon_map.json').read_text())
    for part in ('pe','fabric'):
        for k,h in mapping[part]['outputs'].items():
            require(outputs[part+'/'+k]==h,'remapped '+part)
    for key in ('netlist.v','partition.lef'):
        require(outputs['fabric/'+key]==outputs['local/'+key],'partition drift')
    info,static=compare('pe','global')
    log=(BUILD/'pe/pe.log').read_text()
    require('PE_GLOBAL_DONE' in log,'PE placement')
    pe=dict(links=info,area_um2=field(r'^Design area (\d+) u',log),routing=routing(log),
            pvt=coverage('pe','global',static))
    if detail:
        drt=(BUILD/'pe/detail.log').read_text()
        require('PE_DETAIL_DONE' in drt,'partial detailed route')
        pe['detailed']=dict(violations=[int(v) for v in re.findall(r'Number of violations = (\d+)',drt)],
                ignored_rules=drt.count('DRT-0349'),pvt=coverage('pe','detailed',static))
    layouts={}
    for part,dr in (('fabric','initial'),('local','local')):
        info,static=compare(part,'placed')
        routed=sha256()
        with (BUILD/dr/'global.def').open('rb') as f:
            for line in f:
                if not line.startswith(b'GCELLGRID '):
                    routed.update(line)
        require(outputs[part+'/placed.def']==routed.hexdigest(),'global routing changed the placement')
        layout=dict(placement=placement(part),links=info,trial=gr(dr,'initial',static),
                    paths_typ=boundaries(dr,'typ'))
        if part=='fabric':
            layout['placed']=coverage(part,'placed',static)
        elif refined:
            require(outputs['local/global.def']==outputs['refined/global.def'],'refinement moved cells')
            layout['refined']=gr('refined','refined',static)
            layout['refined_paths']={corner:boundaries('refined',corner) for corner in PVT}
        layouts[part]=layout
    return dict(source_sha256=sources(),outputs=outputs,pe=pe,layouts=layouts,
                pvt_V_logicC_sramC=dict(typ=[1.2,25,25],slow=[1.08,125,125],fast=[1.32,-40,-55]),
                top_detailed=False,signoff=False,trial_congestion_iterations=0,
                refined_congestion_iterations=1 if refined else None)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--openroad',type=Path,default=LOCAL/'usr/bin/openroad')
    parser.add_argument('--stage',choices=STAGES+('all','detail','extracted','route','corners','paths.fabric.typ'))
    parser.add_argument('--initial-only',action='store_true',help='skip one-iteration reroute')
    parser.add_argument('--detail',action='store_true',help='also audit PE detailed routing and RCX')
    args=parser.parse_args()
    if args.stage:
        run(args.openroad,args.stage)
    else:
        data=summarize(not args.initial_only,args.detail)
        write(FLOW,data)
        print('Joint placement and timing reviewed, top is not signed off.')
