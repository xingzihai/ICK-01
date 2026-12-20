"""Matched SG13G2 top experiments on the v0.9 lane abstract."""
from pathlib import Path
import os, subprocess, shutil, json, argparse
from . import pipe_flow
from .pipe_flow import ROOT, LOCAL, CON, BUILD, OUT, SC, SR, PVT, digest, check, require

WORK = ROOT/'build/spine'
FAB = BUILD/'fabric'
RTL = ROOT/'rtl/ick_spine_array.sv'


def launch(d, script, label, **kw):
    road = Path(os.environ.get('OPENROAD', LOCAL/'usr/bin/openroad')).resolve()
    env = dict(os.environ, SC=str(SC), SR=str(SR), PDK8=str(ROOT/'build/silicon/pdk'),
               T8=str(BUILD), CON8=str(CON), PART='fabric', **kw)
    env.pop('MAKE_LIB', None)
    if road.is_relative_to(LOCAL):
        env['LD_LIBRARY_PATH']=f'{LOCAL}/opt/or-tools/lib:{LOCAL}/usr/lib/x86_64-linux-gnu'
    print(d.name, label, flush=True)
    with (d/(label+'.log')).open('w') as log:
        subprocess.run([road,'-threads','4','-no_splash','-no_init','-exit',CON/(script+'.tcl')],
                       cwd=d,env=env,stdout=log,stderr=subprocess.STDOUT,check=True)


def route(d):
    if d.name=='refined':
        script(d,'route',[('6 : 5','6 : 9')])
    else:
        launch(d,'spine_route','route')
    for corner in PVT:
        launch(d,'pipe_pvt','global_'+corner,CORNER=corner,STAGE='global')
    launch(d,'pipe_bus','bus',CAPS=str(d/'caps.tsv'))
    for corner in PVT:
        launch(d,'pipe_paths','paths_'+corner,CORNER=corner)
    probes(d)
    for rail in ('VDD','VSS'):
        launch(d,'pipe_pg',rail,RAIL=rail)


def probes(d):
    for corner in PVT:
        launch(d,'spine_paths','probe_'+corner,CORNER=corner,SPLIT=str(int(d.name in ('candidate','compact','offset'))))


def refined():
    control('refined')


def control(label='control'):
    d=WORK/label
    d.mkdir(exist_ok=True,parents=True)
    for f in ('placed.odb','placed.def','floor.def','placed.v','partition.lef'):
        shutil.copyfile(FAB/f,d/f)
    route(d)


def script(d,name,edits):
    text=(CON/('pipe_'+name+'.tcl')).read_text()
    for old,new in edits:
        require(text.count(old)==1, 'unexpected script '+old)
        text=text.replace(old,new)
    (d/(name+'.tcl')).write_text(text)
    launch(d, str(d/name), name)


def prepare(d):
    d.mkdir(exist_ok=True,parents=True)
    original=json.loads((OUT/'pipe_map.json').read_text())['fabric']
    for name in ('map.ys','abc.constr','map.abc','partition.lef'):
        shutil.copyfile(FAB/name,d/name)
    require(digest(d/'map.ys')==original['outputs']['map.ys'],'map script drift')
    # Align relative paths with build/pipe/fabric.
    ys=(d/'map.ys').read_text().replace('ick_pipe_array','ick_spine_array')
    ys=ys.replace('read_verilog -sv "', 'read_verilog -sv -DICK_SPINE_MAP cells.v "')
    (d/'map.ys').write_text(ys)
    (d/'cells.v').write_text('(* blackbox *) module sg13g2_and2_2(input A,B,output X); endmodule\n')
    subprocess.run(['yosys','-ql','map.log','map.ys'],cwd=d,check=True)
    script(d,'floor',[('ick_pipe_array','ick_spine_array'),('198+1180.8','1461.6+900')])
    script(d,'place',[('1100','850')])


def candidate():
    d=WORK/'candidate'
    prepare(d)
    launch(d,'spine_eco','eco')
    route(d)


def offset():
    compact('offset')


def compact(label='compact'):
    # Retain the exact same mapped RTL. Spread the SRAM banks within the
    # available strip and limit long-chain clock and signal buffering.
    d=WORK/label
    d.mkdir(exist_ok=True,parents=True)
    for name in ('netlist.v','partition.lef','mapped.json'):
        shutil.copyfile(WORK/'candidate'/name,d/name)
    origin='921.6' if label=='compact' else '(($idx<10) ? 666.6 : 1176.6)'
    script(d,'floor',[('ick_pipe_array','ick_spine_array'),('198+1180.8',origin+'+1020')])
    script(d,'place',[('1100','1300'),('-sink_clustering_size 12',
        '-sink_clustering_size 18 -sink_clustering_max_diameter 450 -distance_between_buffers 1100')])
    route(d)


def margin():
    # Probe the original RTL separately. Keep the exact lane abstract and
    # change the SRAM access margin and the repeater spacing only.
    d=WORK/'margin'
    d.mkdir(exist_ok=True,parents=True)
    for name in ('netlist.v','partition.lef','mapped.json'):
        shutil.copyfile(FAB/name,d/name)
    script(d,'floor',[('198+1180.8','516.6+1110')])
    script(d,'place',[('1100','1200')])
    route(d)


def verify_inputs():
    check()
    record=json.loads((OUT/'pipe_flow.json').read_text())
    for key in ['fabric/'+f for f in ('map.ys','map.abc','abc.constr','partition.lef','placed.def',
                                     'floor.def','placed.v')]+['lane/global.def','lane/floor.def']+[
                                     'lane/lane_'+p+'.lib' for p in PVT]:
        require(digest(BUILD/key)==record['outputs'][key],'rebuild pipe-flow before spine: '+key)
    require(record['source_sha256']==pipe_flow.sources(),'stale pipe flow')


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('stage',choices=['control','refined','margin','candidate','compact','offset','all'])
    args=parser.parse_args()
    verify_inputs()
    for name,stage in [('control',control),('refined',refined),('margin',margin),('candidate',candidate),('compact',compact),('offset',offset)]:
        if args.stage in (name,'all'):
            stage()
