"""Rebuild the three physical levels and audit clocks, PG, wiring and constraints."""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import shutil
from .pipe_map import ROOT, OUT, BUILD, TOP, digest, write
from .pipe_abstract import abstract
from .silicon_map import SC, SR
from .silicon_flow import CON, LOCAL, PVT, field, routing
from .silicon_links import compare, exceptions, read
from .silicon_pdk import check, LOCK
from .silicon_capacity import require

FLOW=OUT/'pipe_flow.json'
CORNER_V_C_C=dict(typ=[1.20,25,25],slow=[1.08,125,125],fast=[1.32,-40,-55])


def run(road,step):
    check()
    env=dict(os.environ,SC=str(SC),SR=str(SR),PDK8=str(ROOT/'build/silicon/pdk'),T8=str(BUILD),CON8=str(CON))
    env.pop('MAKE_LIB',None)
    road=road.resolve()
    if road.is_relative_to(LOCAL):
        env['LD_LIBRARY_PATH']=str(LOCAL/'opt/or-tools/lib')+':'+str(LOCAL/'usr/lib/x86_64-linux-gnu')

    def launch(part,script,name=None,threads=4,**kwargs):
        directory=BUILD/part
        f=directory/((name or script)+'.log')
        print('OpenROAD',part,f.name,flush=True)
        with f.open('w') as log:
            p=subprocess.run([road,'-threads',str(threads),'-no_splash','-no_init','-exit',
                              CON/(script+'.tcl')],env={**env,**kwargs,'PART':part},cwd=directory,
                             stdout=log,stderr=subprocess.STDOUT)
        if p.returncode:
            raise RuntimeError(str(f)+'\n'+f.read_text()[-1200:])

    def screen(part,stage,**kwargs):
        for corner in PVT:
            launch(part,'pipe_pvt',stage+'_'+corner,2,CORNER=corner,STAGE=stage,**kwargs)

    if step=='detail':
        launch('pe','silicon_detail','detail')
        screen('pe','detailed')
        return
    for part in TOP if step=='all' else (step,):
        if part=='pe':
            launch(part,'pipe_pe','pe')
        else:
            abstract(part)
            for script in (['floor','place','eco','route'] if part=='lane' else ['floor','place','route']):
                launch(part,'pipe_'+script,script)
        if part=='fabric':
            # Feed the parent with the six-pass timing abstract during placement.
            # After parent routing, refresh timing with the refined child routes.
            lane=BUILD/'lane'
            for filename in SEED:
                shutil.copy2(lane/filename,lane/('initial_'+filename))
            launch('lane','pipe_refine','route')
            screen('lane','global',MAKE_LIB='1')
            for corner in PVT:
                launch('lane','pipe_paths','paths_'+corner,2,CORNER=corner)
            for rail in ('VDD','VSS'):
                launch('lane','pipe_pg',rail,2,RAIL=rail)
        screen(part,'global',**({} if part=='fabric' else dict(MAKE_LIB='1')))
        if part!='pe':
            for corner in PVT:
                launch(part,'pipe_paths','paths_'+corner,2,CORNER=corner)
        for rail in ('VDD','VSS'):
            launch(part,'pipe_pg',rail,2,RAIL=rail)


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


def coverage(directory,stage,static):
    return {corner:timing(directory,stage,corner,static) for corner in PVT}


def connected(directory):
    for net in ('VDD','VSS'):
        log=(BUILD/directory/(net+'.log')).read_text()
        require(f'All shapes on net {net} are connected.' in log and
                log.rstrip().endswith('CONNECTED '+net),'power grid '+net)
    return True


def boundaries(part,corner):
    text=(BUILD/part/f'paths_{corner}.log').read_text()
    require('MEMBERS ' in text and text.rstrip().endswith('PATHS_DONE'),'STA path sources')
    result={}
    for name,kind,body in re.findall(r'^CHECK (\w+) (max|min)\n(.*?)^FINISHED',text,re.M|re.S):
        p=result.setdefault(name,{})
        p['setup' if kind=='max' else 'hold']=dict(
            start=field(r'^Startpoint: (\S+)',body,str),end=field(r'^Endpoint: (\S+)',body,str),
            slack_ns=field(r'^ *(-?[\d.]+) +slack \(',body,float),
            buffer_steps=len(re.findall(r'\(sg13g2_buf_\d+\)',body)))
        if name=='gate':
            require('gating-check end-point' in body,'clock gate arc not timed')
    require(len(result)==(8 if part=="lane" else 7) and all(len(v)==2 for v in result.values()),'missing path')
    return result


SEED=['route.log','global.def','abstract.lef','lane_typ.lib','lane.guide','overflow.rpt']
SCRIPTS=['pipe_'+n for n in ('common','floor','pe','place','route','pins','top_pins','eco','pg','paths','pvt','refine')]
SCRIPTS+=['silicon_empty','silicon_detail']


def sources():
    src=[Path(__file__),LOCK,OUT/'pipe_map.json',*(ROOT/'tools'/(n+'.py') for n in
         ('silicon_links','silicon_flow','pipe_map','pipe_abstract','silicon_map','array_map'))]
    return {str(p.relative_to(ROOT)):digest(p) for p in [*src,*(CON/(s+'.tcl') for s in SCRIPTS)]}


def files(detail):
    for part in TOP:
        yield from (part+'/'+f for f in ['map.ys','abc.constr','map.abc','mapped.json','netlist.v',
              'placed.def','floor.def','global.def',part+'.guide','VDD.log','VSS.log',
              *['global_'+corner+'.log' for corner in PVT]])
        if part!='fabric':
            yield part+'/abstract.lef'
            for corner in PVT:
                yield part+'/'+part+'_'+corner+'.lib'
        if part!='pe':
            yield from (part+'/'+f for f in ['placed.v','partition.lef','floor.log','place.log','route.log',
                        'overflow.rpt',*['paths_'+corner+'.log' for corner in PVT]])
        if part=='lane':
            yield from ('lane/'+f for f in ['eco.log','io.sv','cells.v',*['initial_'+n for n in SEED]])
    yield 'pe/pe.log'
    yield 'pe/post.v'
    if detail:
        yield from ('pe/'+f for f in ['detail.log','detailed.def','detailed.v','pe.spef','pe.drc',
                                     *['detailed_'+c+'.log' for c in PVT]])


def partition(part,detail=False):
    d=BUILD/part
    pe=part=='pe'
    log=(d/('pe.log' if pe else 'route.log')).read_text()
    require(log.rstrip().endswith('PE_GLOBAL_DONE' if pe else 'PART_GR_DONE'),'incomplete route')
    links,static=compare(d,'global')
    if part=='fabric':
        # The MSB of each exported four-bit W fault code is tied to 0
        # in the child. Prove both ends against DEF before classifying.
        _,local=compare(BUILD/'lane','global')
        require(local.get('w_fault[3]')=='sg13g2_tielo','W fault bit is no longer constant')
        cells,nets=read(d/'floor.def')
        for k in range(8):
            pin=f'w_fault[{4*k+3}]'
            inst=f'cluster[{k}].lane'
            require(cells[inst]==TOP['lane'] and nets[pin]==nets[inst+'/w_fault[3]'],'W fault bit')
            static[pin]='child_tielo'
    width,height=map(int,re.search(r'DIEAREA \( 0 0 \) \( (\d+) (\d+) \)',(d/'placed.def').read_text()).groups())
    r=dict(links=links,die_mm2=width*height/1e12,width_um=width/1000,height_um=height/1000,
           routing=routing(log),area_with_children_um2=field(r'^Design area (\d+) u',log),
           pvt=coverage(part,'global',static),grid_connected=connected(part))
    if not pe:
        place=(d/'place.log').read_text()
        floor=(d/'floor.log').read_text()
        require('FLOOR_DONE' in floor and 'PART_PLACED' in place and
                'Number of I/O w/o sink    0' in floor,'placement')
        r.update(ports=field(r'Number of I/O\s+(\d+)',floor),pdn_missing_via_warnings=floor.count('PDN-0110'),
                 path_groups={corner:boundaries(part,corner) for corner in PVT})
    if part=='lane':
        r['initial_routing']=routing((d/'initial_route.log').read_text())
        require(digest(d/'initial_global.def')==digest(d/'global.def') and
                digest(d/'initial_abstract.lef')==digest(d/'abstract.lef'),'lane outline changed')
        r['hold_buffers']=field(r'Inserted (\d+) hold buffers',(d/'eco.log').read_text())
    if pe and detail:
        text=(d/'detail.log').read_text()
        require('PE_DETAIL_DONE' in text,'incomplete detailed route')
        r['extracted']=dict(violations=[int(v) for v in re.findall(r'Number of violations = (\d+)',text)],
            ignored_rules=text.count('DRT-0349'),pvt=coverage(part,'detailed',static))
    return r


def summarize(detail=False):
    mapping=json.loads((OUT/'pipe_map.json').read_text())
    outputs={name:digest(BUILD/name) for name in files(detail)}
    for part in TOP:
        for name,h in mapping[part]['outputs'].items():
            require(outputs[part+'/'+name]==h,'map handoff '+part+'/'+name)
    return dict(source_sha256=sources(),outputs=outputs,
        partitions={part:partition(part,detail) for part in TOP},
        corner_V_logicC_sramC=CORNER_V_C_C,period_ns=10,top_detailed=False,signoff=False)


if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--openroad',type=Path,default=LOCAL/'usr/bin/openroad')
    ap.add_argument('step',choices=['all','pe','lane','fabric','detail','report','extracted'])
    opt=ap.parse_args()
    if opt.step in ('report','extracted'):
        write(FLOW,summarize(opt.step=='extracted'))
    else:
        run(opt.openroad,opt.step)
