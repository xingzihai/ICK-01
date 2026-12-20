"""Static two-rail PDNSim sweeps on the routed nine-macro stores. No transient signoff."""
from argparse import ArgumentParser
from collections import Counter,defaultdict
from math import isclose, isfinite
import json
import os
from pathlib import Path
import re
import subprocess
if __name__=='__main__':
    os.environ.update(OPENBLAS_NUM_THREADS='1',OMP_NUM_THREADS='1',MKL_NUM_THREADS='1')
import numpy as np

from . import edge_padding_energy as pre
from .shared_common import ROOT,OUT,digest,write

BASE = ROOT/'build/silicon/power'
TCL = ROOT/'constraints/silicon_power.tcl'
PHY = ROOT/'build/physical07'
DESIGNS = ('padded','trim')
VOLTAGE = dict(VDD=1.1,VSS=0.)
CURRENT = .020
# Names denote columns and rows per supply. Adjacent VDD/VSS rows have separate ideal sources.
PLANS = {'2x2':(2,2),'1x5':(1,5),'2x4':(2,4),'2x5':(2,5),'4x8':(4,8)}
require = pre._require


def close(a,b,*,tol=1e-8,absolute=1e-11):
    require(isclose(a,b,rel_tol=tol,abs_tol=absolute),f'disagree: {a} / {b}')


def _refs():
    sources = [TCL,Path(__file__).resolve(),ROOT/'tools/edge_padding_energy.py']
    sources += [OUT/f'edge_{d}_detailed.json' for d in DESIGNS]
    sources += [OUT/f'{name}.json' for name in ('edge_padding_energy','edge_wide','shared_fixtures')]
    return {str(p.relative_to(ROOT)):digest(p) for p in sources}


def sites(text):
    """Snap to actual M6->M7 via anchors, choosing only full-length horizontal rails."""
    require('UNITS DISTANCE MICRONS 2000 ;' in text,'changed units')
    width = int(re.search(r'DIEAREA \( 0 0 \) \( (\d+) 2520000 \)',text)[1])
    grid = text.split('\nSPECIALNETS ')[1].split('\nEND SPECIALNETS')[0]
    result = {p:{} for p in PLANS}
    for net in VOLTAGE:
        part = grid.split('- '+net+' ')[1].split(';')[0]
        ys = sorted(int(y) for x,y,z,w in re.findall(
            r'metal7 2800 \+ SHAPE STRIPE \( (\d+) (\d+) \) \( (\d+) (\d+) \)',part)
            if y==w and int(z)-int(x)>.85*width)
        require(len(set(ys))==len(ys)==28,'bad source rails')
        vias = defaultdict(list)
        for x,y in re.findall(r'metal6 0 \+ SHAPE STRIPE \( (\d+) (\d+) \) via6_',part):
            vias[int(y)].append(int(x))
        for plan,(nx,ny) in PLANS.items():
            coords = []
            for j in range(ny):
                idx = round((j+.5)*28/ny)-1+(net=='VSS')
                y = ys[idx]
                for i in range(nx):
                    ideal = width*(i+.5)/nx
                    x = min(vias[y],key=lambda v:(abs(v-ideal),v))
                    coords.append((x,y))
            require(len(set(coords))==nx*ny,'coincident power contacts')
            result[plan][net] = sorted(coords)
    return result


def activity(directory,real,muxes):
    """Per-pin measured data changes. Remaining handshake and address activity is modeled."""
    held,sha = pre._load_inputs(real)
    row = held[:256].copy()
    packet = row.copy()
    packet[np.arange(256)%8!=0,1024:] = 0
    info = dict(fixture_sha256=sha)
    for phase in ('read','fill'):
        read = phase=='read'
        stream = np.tile(packet[-1],(256,1)) if read else packet
        table = []
        def add(what,name,s):
            require(s.shape==(256,),'bad pin stream')
            toggle = np.count_nonzero(s!=np.roll(s,1))/256
            table.append('set_power_activity -'+what+' {'+name+'} -activity '+
                         str(toggle)+' -duty '+str(float(s.mean())))
        for port,base,width in [('a_data',0,1024),('a_scale',1024,256)]:
            for k in range(width):
                add('input_ports',f'{port}[{k}]',stream[:,base+k])
        for key,val in dict(rst_n=1,a_ok=1,a_valid=not read,allow_fill=not read,rd_en=read,
                            **{'a_count[3]':1,'lookup_count[3]':1}).items():
            add('input_ports',key,np.full(256,int(val)))
        seq = np.arange(256)
        add('input_ports','a_last',(seq==255)&(not read))
        for k in range(8):
            add('input_ports',f'{"rd_addr" if read else "a_seq"}[{k}]',(seq>>k)&1)
        for k in range(1024):
            for b,bank in enumerate(('lo','hi')):
                start = b*128
                values = np.roll(row[np.minimum(seq,127)+start,k],start) if read else np.zeros(256)
                add('pins',f'wide.slice[{k//256}].code_{bank}/rd_out[{k%256}]',values)
            # OpenSTA does not propagate macro activity through these output selectors.
            add('pins',muxes[k]+'/Z',row[:,k] if read else np.zeros(256))
        for k in range(256):
            add('pins',f'scale_ram/rd_out[{k}]',row[:,1024+k] if read else np.zeros(256))
        (directory/f'{phase}.tcl').write_text('\n'.join(table)+'\n')
        info[phase+'_annotated_pins'] = len(table)
        info[phase+'_input_data_edges'] = int(np.count_nonzero(stream!=np.roll(stream,1,axis=0)))
    info['read_data_edges'] = int(np.count_nonzero(row!=np.roll(row,1,axis=0))*16)
    info['read_wrap_edges'] = int(np.count_nonzero(row[0]!=row[-1]))
    close(info['read_data_edges']-info['read_wrap_edges'],pre._read('edge_wide')['jobs'][0]['source_toggles'])
    return info


def output_muxes(layout):
    muxes = {int(i):name for name,i in re.findall(
        r'^ MUX2_X2 (\w+) \([^;]+?\.Z\(rd_data\[(\d+)\]\)\);',(layout/'detailed.v').read_text(),re.M)}
    require(set(muxes)==set(range(1024)) and len(set(muxes.values()))==1024,'changed output drivers')
    return muxes


def prepare(args,design):
    d = BASE/design
    d.mkdir(exist_ok=True,parents=True)
    layout = ROOT/'build/edge'/design
    ref = pre._read('edge_'+design+'_detailed')
    require(ref['stage']=='detailed' and ref['route_drc_empty'],'route not committed')
    for key in ('routed.def','boundary.sdc','store.spef','detailed.v'):
        require(digest(layout/key)==ref['outputs'][key],'changed '+key)
    for filename,h in ref['tech'].items():
        require(digest(args.techdir/filename)==h,'changed process LEF')
    for key in ('fakeram45_128x256.lef','setRC.tcl'):
        require(digest(args.macrodir/key)==ref['macro_files'][key],'changed '+key)
    require(digest(args.lib)==pre.LIB_SHA,'wrong standard cells')
    pre._macro(args.memdir,'scale')
    muxes = output_muxes(layout)
    info = activity(d,args.real,muxes)
    coords = sites((layout/'routed.def').read_text())
    for plan,rails in coords.items():
        for net,pads in rails.items():
            (d/f'{plan}.{net}.loc').write_text(''.join(
                f'{x/2000:.4f},{y/2000:.4f},1.0,{VOLTAGE[net]:.1f}\n' for x,y in pads))
    return d,layout,coords,info


def run(args,d,layout):
    env = dict(os.environ,ICK_STORE=str(layout),TECHDIR=str(args.techdir.resolve()),
               MACRODIR=str(args.macrodir.resolve()),ICK_LIB=str(args.lib.resolve()),
               ICK_MEMDIR=str(args.memdir.resolve()),ICK_PLANS=' '.join(PLANS),
               OPENBLAS_NUM_THREADS='1',OMP_NUM_THREADS='1',MKL_NUM_THREADS='1')
    exe = args.openroad.resolve()
    local = PHY/'local'
    if exe.is_relative_to(local):
        env['LD_LIBRARY_PATH'] = f'{local}/opt/or-tools/lib:{local}/usr/lib/x86_64-linux-gnu'
    version = subprocess.check_output([exe,'-version'],text=True,env=env).strip()
    require(version==pre._read('edge_'+layout.name+'_detailed')['openroad'],'different solver')
    log = d/'power.log'
    with log.open('w') as f:
        result = subprocess.run([exe,'-threads','1','-no_init','-no_splash','-exit',str(TCL)],
                                cwd=d,env=env,stdout=f,stderr=subprocess.STDOUT,timeout=600)
    text = log.read_text()
    if (result.returncode or not text.rstrip().endswith('SILICON_POWER_COMPLETE') or
            re.search(r'(?m)^\[(?:ERROR|WARNING)',text)):
        raise RuntimeError(f'OpenROAD: inspect {log}\n{text[-900:]}')
    return version


def arguments():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--lib',type=Path,default=pre.LIB)
    parser.add_argument('--memdir',type=Path,default=pre.MEMDIR)
    parser.add_argument('--real',type=Path,default=pre.FIXTURE)
    parser.add_argument('--techdir',type=Path,default=PHY/'download')
    parser.add_argument('--macrodir',type=Path,default=ROOT/'build/shared/physical')
    parser.add_argument('--openroad',type=Path,default=PHY/'local/usr/bin/openroad')
    parser.add_argument('--verify',action='store_true')
    return parser.parse_args()


# Each column uses the same total current. The first is solved directly by PDNSim.
# SRAM is assigned by active bank width and access rate. Only the low-bank stress
# case deliberately concentrates the code-macro current in one half of a tile.
PROFILES = {'fill50':('fill',.5,False),'fill20':('fill',.2,False),'fill80':('fill',.8,False),
            'read50':('read',.5,False),'read20':('read',.2,False),'read80':('read',.8,False),
            'low80':('read',.8,True)}
LEVELS_MA = (10,20,40)
BUDGET_MV = 55.


def power_maps(d,layout):
    raw,profile = {},{}
    mux_names = set(output_muxes(layout).values())
    for phase in ('fill','read'):
        rows = {}
        for line in (d/f'{phase}.power').read_text().splitlines()[3:]:
            i,s,l,t,key = line.split()
            v = float(t)
            require(key not in rows and v>=0 and isfinite(v),'invalid instance power')
            close(v,float(i)+float(s)+float(l),tol=2e-6)
            rows[key] = v
        macro = {name for name in rows if name.startswith(('scale_ram','wide.slice'))}
        require(len(macro)==9 and 'scale_ram' in macro,'macro inventory changed')
        logic = sum(v for k,v in rows.items() if k not in macro)
        driver = sum(rows[k] for k in mux_names)
        require((driver>.001)==(phase=='read'),'missing or stale MUX activity')
        raw[phase] = rows
        profile[phase] = dict(stdcell_mW=logic*1e3,output_mux_mW=driver*1e3,
                              rejected_fake_macro_mW=sum(rows[k] for k in macro)*1e3)
    names = sorted(raw['fill'])
    require(names==sorted(raw['read']),'different instance set')
    weights = np.zeros((len(names),len(PROFILES)))
    for col,(phase,fraction,low) in enumerate(PROFILES.values()):
        ma = [0 if k not in macro else 1 if k=='scale_ram' else
              (8 if k.endswith('_lo') else 0) if low else 4 for k in names]
        require(sum(ma)==33,'unexpected macro naming')
        logic = np.array([raw[phase][k] if k not in macro else 0. for k in names])
        weights[:,col] = CURRENT*(fraction*np.array(ma)/33+(1-fraction)*logic/logic.sum())
    return names,weights,profile


def parse_spice(path,net,coords):
    ids = {}
    def node(key):
        return ids.setdefault(key,len(ids))
    aa,bb,ohms,sinks,source = [],[],[],{},{}
    with path.open() as fp:
        for line in fp:
            if line.startswith('R'):
                _,a,b,r = line.split()
                require(r.startswith('R=') and a!=b,'bad resistor')
                aa.append(node(a))
                bb.append(node(b))
                ohms.append(float(r[2:]))
            elif line.startswith(('I','V')):
                _,a,gnd,dc,value = line.split()
                require(gnd=='0' and dc=='DC','not a static model')
                which = sinks if line.startswith('I') else source
                j = node(a)
                require(j not in which and float(value)>=0,'duplicate source or negative current')
                which[j] = float(value)
    labels = list(ids)
    actual = {j:tuple(map(int,labels[j].split('_')[2:])) for j in source
              if labels[j].startswith('Node_metal7_')}
    expect = {}
    for x,y in coords:
        matches = [j for j,(u,v) in actual.items() if max(abs(x-u),abs(y-v))<=1000]
        require(len(matches)==1,'requested 1 um square missed or shorted two supply nodes')
        expect[matches[0]] = VOLTAGE[net]
    require(len(expect)==len(coords),'aliased supplies')
    require(source==expect,'source count, position or voltage changed')
    resistors = np.array(ohms)
    require(len(ohms)>0 and np.all(np.isfinite(resistors)&(resistors>0)),'nonpositive resistance')
    return ids,np.array(aa),np.array(bb),resistors,sinks,np.array(list(expect))


def solve(n,a,b,r,src,loads):
    """Dirichlet boundary at ideal sources. Solve positive voltage losses for either rail."""
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components
    from scipy.sparse.linalg import splu
    require(len(src)>0 and len(np.unique(src))==len(src) and np.all(loads>=0) and
            not np.any(loads[src]),'invalid source or load map')
    g = 1/r
    matrix = coo_matrix((np.r_[g,g,-g,-g],(np.r_[a,b,a,b],np.r_[a,b,b,a])),shape=(n,n)).tocsc()
    count,_ = connected_components(matrix,directed=False)
    require(count==1,'disconnected supply')
    keep = np.ones(n,dtype=bool)
    keep[src] = False
    v = np.zeros_like(loads,dtype=float)
    lu = splu(matrix[keep,:][:,keep].tocsc(),permc_spec='MMD_AT_PLUS_A')
    v[keep] = lu.solve(loads[keep])
    residual = matrix@v-loads
    injected = -residual[src]
    currents = (v[a]-v[b])*g[:,None]
    error = np.max(abs(residual[keep]),axis=0)
    require(np.all(np.isfinite(v)) and v.min()>-1e-10 and injected.min()>-1e-10 and
            error.max()<1e-9,'unphysical solution or KCL residual')
    loss = np.sum(currents**2*r[:,None],axis=0)
    for i in range(loads.shape[1]):
        close(injected[:,i].sum(),loads[:,i].sum(),tol=2e-7)
        close(np.sum(loads[:,i]*v[:,i]),loss[i],tol=2e-7)
    return v,abs(currents),injected,error,loss


def _terminals(file,net,ids,names):
    rows = {}
    with file.open() as fp:
        require(next(fp).startswith('Instance,Terminal,Layer,'),'wrong voltage table')
        for line in fp:
            name,rail,metal,x,y,value = line.strip().split(',')
            name = name.replace('\\','')
            key = f'ITermNode_{metal}_{round(2000*float(x))}_{round(2000*float(y))}'
            require(rail==net and name not in rows and key in ids,'unknown terminal')
            rows[name] = ids[key],abs(VOLTAGE[net]-float(value))
    require(sorted(rows)==names,'missing or unpowered instance')
    nodes,v = zip(*(rows[n] for n in names),strict=True)
    require(len(set(nodes))==len(nodes),'aliased supply pins')
    return np.array(nodes),np.array(v)


def _metal(key):
    return int(key.split('_')[1][5:]) if key.startswith('Node_metal') else 0


def separated(a,b,r,src,load,nodes,names):
    """Separate each macro's 33 M4 stripes, sharing current equally without hidden bridges."""
    keep = np.ones(len(load),dtype=bool)
    by_macro = {}
    adj = load.copy()
    for j,name in enumerate(names):
        if not name.startswith(('wide.slice','scale_ram')):
            continue
        pin = nodes[j]
        edges = (a==pin)|(b==pin)
        taps = np.where(a[edges]==pin,b[edges],a[edges])
        require(len(set(taps))==33 and len(taps)==33 and (r[edges]==.001).all(),
                'unexpected contacts on macro')
        keep[pin] = False
        adj[taps] += load[pin]/33
        by_macro[j] = taps
    require(len(by_macro)==9,'missing macro')
    use = keep[a]&keep[b]
    ids = np.cumsum(keep)-1
    vv,amps,_,_,_ = solve(int(keep.sum()),ids[a[use]],ids[b[use]],r[use],ids[src],adj[keep])
    terminals = vv[ids[nodes]]
    for j,taps in by_macro.items():
        terminals[j] = vv[ids[taps]].max(axis=0)
    return terminals*1000


def rail(d,plan,net,coords,names,target):
    base = plan+'.'+net
    ids,a,b,r,sinks,src = parse_spice(d/(base+'.sp'),net,coords)
    labels = list(ids)
    nodes,measured = _terminals(d/(base+'.volt'),net,ids,names)
    actual = np.zeros(len(ids))
    for i,amps in sinks.items():
        actual[i] = amps
    require(set(sinks)<=set(nodes),'current outside mapped terminals')
    require(np.allclose(actual[nodes],target[:,0],rtol=.00055,atol=1e-11),
            'PDNSim override semantics or current profile changed')
    load = np.zeros((len(ids),len(PROFILES)))
    load[nodes] = target
    v,amp,injected,error,loss = solve(len(ids),a,b,r,src,load)
    layer = np.array([_metal(label) for label in labels])
    bot,top = np.minimum(layer[a],layer[b]),np.maximum(layer[a],layer[b])
    grid = np.flatnonzero(bot>0)
    metal = np.flatnonzero((bot>0)&(bot==top))
    via = np.flatnonzero((bot>0)&(bot!=top))
    require(len(grid)==len(metal)+len(via) and len(via)>0,'bad metal inventory')
    em = np.loadtxt(d/(base+'.em'),skiprows=1,delimiter=',',usecols=(6,))
    require(len(em)==len(grid),'missing branch currents')
    # Compare sorted distributions because PDNSim rounds both node coordinates and currents.
    difference = np.max(abs(np.sort(em)-np.sort(amp[grid,0])))
    vdiff = np.max(abs(measured-v[nodes,0]))
    require(vdiff<3e-6 and difference<1e-6,'independent voltage or branch mismatch')
    close(em.max(),amp[grid,0].max(),tol=.001)
    def peak(idx,col):
        i = idx[np.argmax(amp[idx,col])]
        return dict(mA=float(amp[i,col]*1000),endpoints=[labels[a[i]],labels[b[i]]])
    rows = {}
    for i,tag in enumerate(PROFILES):
        rows[tag] = dict(peak_mV=float(v[nodes,i].max()*1000),
                         source_mA=(injected[:,i]*1000).tolist(),
                         max_kcl_residual_A=float(error[i]),loss_mW=float(loss[i]*1000),
                         metal=peak(metal,i),via=peak(via,i))
    model = dict(nodes=len(ids),resistors=len(r),metal_resistors=len(metal),via_resistors=len(via),
                 terminals=len(nodes),requested_um=[[x/2000,y/2000] for x,y in coords],
                 source_um=[[int(k)/2000 for k in labels[j].split('_')[2:]] for j in src],
                 pdnsim_sink_mA=float(actual.sum()*1000),
                 pdnsim_peak_mV=float(measured.max()*1000),pdnsim_peak_current_mA=float(em.max()*1000),
                 max_voltage_error_uV=float(vdiff*1e6),max_sorted_current_error_uA=float(difference*1e6),
                 profiles=rows)
    return model,v[nodes]*1000,measured*1000,separated(a,b,r,src,load,nodes,names)


def summarize(d,layout,coords):
    names,target,profiles = power_maps(d,layout)
    text = (d/'power.log').read_text()
    n = int(re.search(r'Created (\d+) components',text)[1])
    require(len(names)==n,'unexpected cell count')
    for net in VOLTAGE:
        require(f'All shapes on net {net} are connected.' in text,'failed connectivity')
    data = {}
    for plan in PLANS:
        rails,losses,observed,stress_taps = {},{},{},{}
        for net in VOLTAGE:
            rails[net],losses[net],observed[net],stress_taps[net] = rail(d,plan,net,coords[plan][net],names,target)
        paired = losses['VDD']+losses['VSS']
        split = stress_taps['VDD']+stress_taps['VSS']
        modes = {}
        for i,key in enumerate(PROFILES):
            k = np.argmax(paired[:,i])
            peak = float(paired[k,i])
            dissipated = float(np.sum(target[:,i]*paired[:,i]))
            close(dissipated,sum(x['profiles'][key]['loss_mW'] for x in rails.values()),tol=2e-7)
            modes[key] = dict(peak_mV=peak,instance=names[k],split_peak_mV=float(split[:,i].max()),
                              split_instance=names[int(np.argmax(split[:,i]))],vdd_drop_mV=float(losses['VDD'][k,i]),
                              ground_rise_mV=float(losses['VSS'][k,i]),loss_mW=dissipated,
                              p99_mV=float(np.percentile(paired[:,i],99)),
                              current_for_55mV_mA=CURRENT*1000*BUDGET_MV/peak)
        worst = max(modes,key=lambda k:modes[k]['peak_mV'])
        stress = {str(x):modes[worst]['peak_mV']*x/(CURRENT*1000) for x in LEVELS_MA}
        data[plan] = dict(rails=rails,profiles=modes,worst_profile=worst,
                          split_max_mV=max(m['split_peak_mV'] for m in modes.values()),worst_mV_by_mA=stress,
                          pdnsim_paired_peak_mV=float((observed['VDD']+observed['VSS']).max()))
    return dict(instances=n,activity_proxy=profiles,plans=data)


def build(args,*,replay=False):
    import scipy
    refs = _refs()
    results = {}
    for design in DESIGNS:
        d,layout,pads,inputs = prepare(args,design)
        if replay:
            version = pre._read('edge_'+design+'_detailed')['openroad']
        else:
            version = run(args,d,layout)
        results[design] = summarize(d,layout,pads)
        print(design,[(k,round(x['worst_mV_by_mA']['20'],2),round(x['split_max_mV'],2))
                      for k,x in results[design]['plans'].items()],flush=True)
    require(refs==_refs(),'input changed during generation')
    return dict(source_sha256=refs,openroad=version,scipy=scipy.__version__,
                activity=inputs,designs=results,current_mA=20,trial_budget_mV=BUDGET_MV,
                levels_mA=list(LEVELS_MA),scenarios={k:list(v) for k,v in PROFILES.items()},
                transient=False,signoff=False,production_sram=False)


def verify_power_grid(report):
    require(report['source_sha256']==_refs() and not report['transient'] and
            not report['signoff'] and not report['production_sram'] and
            report['current_mA']==CURRENT*1000 and report['levels_mA']==list(LEVELS_MA) and
            report['trial_budget_mV']==BUDGET_MV and set(report['designs'])==set(DESIGNS) and
            report['scenarios']=={k:list(v) for k,v in PROFILES.items()},'stale IR report')
    act = report['activity']
    require(act['fixture_sha256'] in (pre._read('shared_fixtures')['array_npz_sha256'],
                                      pre._read('shared_fixtures')['npz_sha256']) and
            act['read_data_edges']-act['read_wrap_edges']==pre._read('edge_wide')['jobs'][0]['source_toggles']
            and act['read_input_data_edges']==0 and act['fill_input_data_edges']==139236 and
            act['read_annotated_pins']==act['fill_annotated_pins']==4624,'missing activity')
    for design,res in report['designs'].items():
        require(report['openroad']==pre._read('edge_'+design+'_detailed')['openroad'] and
                set(res['plans'])==set(PLANS),'missing source sweep')
        for name,plan in res['plans'].items():
            nx,ny = PLANS[name]
            require(set(plan['profiles'])==set(PROFILES) and set(plan['rails'])==set(VOLTAGE),
                    'missing sensitivity')
            for rail_ in plan['rails'].values():
                require(rail_['terminals']==res['instances']>20000 and
                        rail_['metal_resistors']+rail_['via_resistors']<rail_['resistors'] and
                        rail_['max_voltage_error_uV']<3 and rail_['max_sorted_current_error_uA']<1 and
                        len(rail_['source_um'])==len(set(map(tuple,rail_['source_um'])))==nx*ny,
                        'incomplete source or branch audit')
                close(rail_['pdnsim_sink_mA'],20,tol=.00055)
                for point,site in zip(rail_['requested_um'],rail_['source_um'],strict=True):
                    require(max(abs(x-y) for x,y in zip(point,site,strict=True))<=.5,'source off grid')
                for tag,mode in rail_['profiles'].items():
                    require(len(mode['source_mA'])==nx*ny and min(mode['source_mA'])>=0 and
                            mode['max_kcl_residual_A']<1e-9 and 0<mode['loss_mW'] and
                            mode['metal']['mA']>0 and mode['via']['mA']>0,'invalid currents')
                    close(sum(mode['source_mA']),20,tol=2e-7)
                    if tag=='fill50':
                        close(mode['peak_mV'],rail_['pdnsim_peak_mV'],absolute=.003)
                        close(max(mode['metal']['mA'],mode['via']['mA']),
                              rail_['pdnsim_peak_current_mA'],tol=.001)
            modes = plan['profiles']
            close(modes['fill50']['peak_mV'],plan['pdnsim_paired_peak_mV'],absolute=.006)
            for tag,mode in modes.items():
                peak = mode['peak_mV']
                require(0<mode['p99_mV']<=peak and mode['split_peak_mV']>0,'invalid voltage')
                close(mode['vdd_drop_mV']+mode['ground_rise_mV'],peak)
                close(mode['loss_mW'],sum(n['profiles'][tag]['loss_mW'] for n in plan['rails'].values()),
                      tol=2e-7)
                close(mode['current_for_55mV_mA']*peak,20*BUDGET_MV)
            close(plan['split_max_mV'],max(r['split_peak_mV'] for r in modes.values()))
            worst = max(r['peak_mV'] for r in modes.values())
            close(worst,modes[plan['worst_profile']]['peak_mV'])
            for level in LEVELS_MA:
                close(plan['worst_mV_by_mA'][str(level)],worst*level/20)
    return True


if __name__=='__main__':
    args = arguments()
    result = pre._read('silicon_power') if args.verify else build(args)
    verify_power_grid(result)
    if not args.verify:
        write(OUT/'silicon_power.json',result)
    print('Verified PDNSim, two rails, two layouts, five source plans and seven load maps.')
