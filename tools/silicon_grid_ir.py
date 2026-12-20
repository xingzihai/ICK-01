"""Static IR sensitivity on the IHP floorplan. Source points, current maps and split rails are scenarios."""
from argparse import ArgumentParser
from array import array
from collections import Counter, defaultdict
import json
import os
from pathlib import Path
import re
if __name__=='__main__':
    os.environ.update(OPENBLAS_NUM_THREADS='1', OMP_NUM_THREADS='1', MKL_NUM_THREADS='1')
import numpy as np
from . import silicon_grid as grid
from .shared_common import ROOT, OUT, digest, write
from .silicon_power import close

require = grid.require
TECH = grid.LEF.parents[1]/'sg13g2_stdcell/lef/sg13g2_tech.lef'
DIE_NM = [11136000,6804000]
PLANS = {'4x4':(4,4),'8x6':(8,6),'12x8':(12,8)}
# Proportions of total current sourced to SRAM, PE, standard-cell rails,
# and SRAM power supplied via the VDDARRAY! terminal within the first share.
PROFILES = {'sram_tt':[1.,0.,0.,.7], 'pe60':[.3,.6,.1,.7],
            'sram70':[.7,.2,.1,.7], 'pe60_periphery':[.3,.6,.1,.1]}
BUDGET_MV = 60.
SWEEP_A = (.25,.5,1.)
GRID = OUT/'silicon_grid.json'
LOCAL_GRID = OUT/'silicon_local_grid.json'


def tech_rc(tech):
    layers = {}
    for name,body in re.findall(r'(?ms)^LAYER (\w+)\n(.*?)^END \1$',tech.read_text()):
        match = re.findall(r'(?m)^\s*RESISTANCE (?:RPERSQ )?([.\d]+) ;',body)
        if match:
            value, = match
            layers[name] = float(value)
    sheet = {l:layers[l] for l in grid.LAYERS[1:]}
    cuts = {l:layers[l] for l in ['Via1','Via2','Via3','Via4','TopVia1','TopVia2']}
    return {'ohm_per_square':sheet,'ohm_per_cut':cuts,'tech_sha256':digest(tech)}


def activity():
    clock = json.loads((OUT/'silicon_energy.json').read_text())['clock_pJ']['typ']
    reads = {k:clock[k]['read'] for k in grid.BLOCKS}
    # The two W pages each serve 2048 requests over a complete sweep.
    w = (reads['2048x64']+reads['2048x32'])*4096 + reads['1024x16']*512
    a = (16 + 4/8)*reads['256x64']*4096
    close(w,781595.392)
    mw = (8*w+a)/4096*.1
    return dict(read_pJ=reads,w_lane_pJ=w,a_pJ=a,cycles=4096,frequency_MHz=100,
                nominal_V=1.2,sram_mW=mw,sram_A=mw/1200)


def weights(pins,work):
    out = {}
    for inst,kind,pin in pins.values():
        if inst in out or kind==grid.PE:
            continue
        name = inst.replace('\\','')
        block = kind.split('_')[3]
        if name.startswith('activations.'):
            require(block=='256x64','unexpected activation SRAM')
            reads = 512 if '.scale[' in name else 4096
        else:
            require('.bank[0].' in name or '.bank[1].' in name,'unexpected weight SRAM')
            reads = 0 if '.bank[1].' in name else 512 if block=='1024x16' else 2048
        out[inst] = work['read_pJ'][block]*reads
    require(len(out)==100 and sum(x>0 for x in out.values())==60,'active bank count')
    total = sum(out.values())
    close(total,work['a_pJ']+work['w_lane_pJ']*8)
    return {k:v/total for k,v in out.items()}


def sources(top,nx,ny):
    # Snap one ideal source per tile to a TopMetal2 contact on this rail.
    ids,xy = [],[]
    for j in range(ny):
        y = (j+.5)*DIE_NM[1]/ny
        row = min(top,key=lambda v:(abs(y-v),v))
        for i in range(nx):
            x = (i+.5)*DIE_NM[0]/nx
            col = min(top[row],key=lambda u:(abs(x-u),u))
            xy.append([col,row])
            ids.append(top[row][col])
    require(len(set(ids))==nx*ny,'duplicate supply source')
    return np.array(ids),xy


def network(g,vias,points,tech,net,work):
    taps = defaultdict(dict)
    via_r = list(tech['ohm_per_cut'].values())
    ohms = array('d')
    a,b = array('i'),array('i')
    n = 0

    def node(i,p):
        nonlocal n
        if p not in taps[i]:
            taps[i][p] = n
            n += 1
        return taps[i][p]

    def edge(i,j,r):
        a.append(i)
        b.append(j)
        ohms.append(r)

    # No routing on intermediate M2/M3. The geometry audit requires exact stacked centers.
    first = [next(v for v in vias.values() if v[0]==l) for l in (1,2,3)]
    require(sum(v[0]<=3 for v in vias.values())==3,'unexpected stack type')
    series = sum(r/v[1] for v,r in zip(first,via_r[:3],strict=True))
    for (rail,tag),coords in points.items():
        if rail!=net:
            continue
        l,cuts,bot,top = vias[tag]
        if l in (2,3):
            continue
        hi = 4 if l==1 else l+1
        if l==1:
            top = first[2][3]
        r = series if l==1 else via_r[l-1]/cuts
        for code in coords:
            x,y = code>>32,code&0xffffffff
            lo_idx = g.contact(net,l,x,y,bot)
            hi_idx = g.contact(net,hi,x,y,top)
            edge(node(lo_idx,x if l%2 else y),node(hi_idx,x if hi%2 else y),r)

    nv = len(a)
    require(len(taps)==sum(x[0]==net for x in g.box) and not g.beyond and
            all(g.find(i)==i for i in taps),'untapped stripe, overhang or touching stripe')
    top = {}
    std_len = sum(x2-x1 for rail,l,x1,_,x2,_ in g.box if rail==net and l==1)
    macro = Counter(g.pin[i] for i in taps if i in g.pin)
    shares = weights(g.pin,work)
    profiles = np.array(list(PROFILES.values())).T
    sram,pe,std,arr = profiles
    targets = np.array([work['sram_A'],1.,1.,1.])
    loads = np.zeros((n,len(PROFILES)))
    for idx,pts in taps.items():
        rail,l,x1,y1,x2,y2 = g.box[idx]
        width = y2-y1 if l%2 else x2-x1
        r_nm = tech['ohm_per_square'][grid.LAYERS[l]]/width
        line = sorted(pts.items())
        for (x,u),(y,v) in zip(line,line[1:]):
            edge(u,v,(y-x)*r_nm)
        if l==7:
            mid = (y1+y2)//2
            require(mid not in top,'split TopMetal2 line')
            top[mid] = pts
        elif l==1:
            loads[list(pts.values())] = std*((x2-x1)/std_len/len(pts))
        elif idx in g.pin:
            inst,kind,pin = g.pin[idx]
            if kind==grid.PE:
                frac = pe/16
            else:
                split = {'VSS!':1.,'VDDARRAY!':arr,'VDD!':1.-arr}[pin]
                frac = sram*shares[inst]*split
            loads[list(pts.values())] = frac/(macro[g.pin[idx]]*len(pts))

    loads *= targets
    for actual,target in zip(loads.sum(axis=0),targets,strict=True):
        close(actual,target)
    return (n,np.asarray(a),np.asarray(b),np.asarray(ohms)),loads,top,nv


def solve(n,a,b,r,src,loads):
    """Solve the grounded positive-definite conductance matrix without pivot fill-in."""
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components
    from scipy.sparse.linalg import splu
    require(len(src)>0 and len(np.unique(src))==len(src) and np.all(loads>=0) and
            not np.any(loads[src]) and np.all(r>0),'invalid conductance or load map')
    g = 1/r
    lap = coo_matrix((np.r_[g,g,-g,-g],(np.r_[a,b,a,b],np.r_[a,b,b,a])),shape=(n,n)).tocsc()
    require(connected_components(lap,directed=False,return_labels=False)==1,'disconnected supply')
    keep = np.ones(n,dtype=bool)
    keep[src] = False
    v = np.zeros_like(loads,dtype=float)
    lu = splu(lap[keep,:][:,keep].tocsc(),permc_spec='MMD_AT_PLUS_A',
              diag_pivot_thresh=0., options={'SymmetricMode':True})
    v[keep] = lu.solve(loads[keep])
    del lu
    residual = lap@v-loads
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


def rail_cases(net,model,loads,top,nvias):
    rows = {}
    for plan,(nx,ny) in PLANS.items():
        print(net,plan,model[0],len(model[1]),flush=True)
        ids,xy = sources(top,nx,ny)
        v,c,inj,error,loss = solve(*model,ids,loads)
        data = {}
        for j,prof in enumerate(PROFILES):
            data[prof] = dict(worst_mV=float(v[:,j].max()*1e3),
                              load_weighted_mV=float(loads[:,j]@v[:,j]*1e3/loads[:,j].sum()),
                              sum_source_A=float(inj[:,j].sum()),peak_source_mA=float(inj[:,j].max()*1e3),
                              peak_metal_mA=float(c[nvias:,j].max()*1e3),
                              peak_via_array_mA=float(c[:nvias,j].max()*1e3),
                              kcl_max_A=float(error[j]),loss_mW=float(loss[j]*1e3))
        rows[plan] = dict(source_xy_nm=xy,profiles=data)
    return dict(nodes=model[0],branches=len(model[1]),via_branches=nvias,plans=rows)


def envelope(rails):
    out = {}
    for plan in PLANS:
        worst,loss = {},{}
        for p in PROFILES:
            pair = [r['plans'][plan]['profiles'][p] for r in rails.values()]
            worst[p] = sum(q['worst_mV'] for q in pair)
            loss[p] = sum(q['loss_mW'] for q in pair)
        sram = worst.pop('sram_tt')
        sram_loss = loss.pop('sram_tt')
        peak = max(worst.values())
        out[plan] = dict(sram_tt_mV=sram,sram_tt_loss_mW=sram_loss,
                         worst_profile=max(worst,key=worst.get),max_A_at_budget=BUDGET_MV/peak,
                         sweep=[dict(current_A=i,upper_mV={k:v*i for k,v in worst.items()},
                                     loss_mW={k:v*i*i for k,v in loss.items()}) for i in SWEEP_A])
    return out


def references(local):
    return {f.name:digest(f) for f in [LOCAL_GRID if local else GRID,Path(__file__),Path(grid.__file__),ROOT/'tools/silicon_power.py']}


def analyze(directory=None,lef=grid.LEF,tech=TECH,local=False):
    directory = directory or (grid.LOCAL if local else grid.FAB)
    geom = json.loads((LOCAL_GRID if local else GRID).read_text())
    grid.verify_grid(geom)
    with (directory/'floor.def').open() as fp:
        require(f'DIEAREA ( 0 0 ) ( {DIE_NM[0]} {DIE_NM[1]} ) ;' in ''.join(next(fp) for _ in range(6)),
                'die size')
    g,v,p,meta = grid.load(directory,lef)
    require(meta['sources']==geom['sources'],'stale geometry check')
    rc,work = tech_rc(tech),activity()
    rails = {net:rail_cases(net,*network(g,v,p,rc,net,work)) for net in grid.USES}
    return dict(sources=references(local),tech=rc,work=work,profiles=PROFILES,rails=rails,
                combined=envelope(rails),budget_mV=BUDGET_MV,signoff=False)


def verify_grid_ir(obj,local=False):
    geom = json.loads((LOCAL_GRID if local else GRID).read_text())
    grid.verify_grid(geom)
    require(not obj['signoff'] and obj['sources']==references(local) and obj['work']==activity() and
            obj['profiles']==PROFILES and obj['budget_mV']==BUDGET_MV,'stale grid IR inputs')
    require(list(obj['rails'])==list(grid.USES),'rails missing')
    for net,rail in obj['rails'].items():
        ops = geom['rails'][net]
        nv = sum(ops['arrays'][str(i)] for i in (1,4,5,6))
        n = rail['nodes']
        require(nv==rail['via_branches'] and nv<n<=2*nv and
                rail['branches']==nv+n-ops['rectangles'] and set(rail['plans'])==set(PLANS),'wrong graph')
        for name,plan in rail['plans'].items():
            nx,ny = PLANS[name]
            loc = plan['source_xy_nm']
            require(len(set(map(tuple,loc)))==len(loc)==nx*ny and
                    all(0<x<DIE_NM[0] and 0<y<DIE_NM[1] for x,y in loc),'source plan')
            require(set(plan['profiles'])==set(PROFILES),'incomplete profiles')
            for profile,d in plan['profiles'].items():
                amps = obj['work']['sram_A'] if profile=='sram_tt' else 1.
                close(d['sum_source_A'],amps,tol=2e-7)
                close(d['loss_mW'],d['load_weighted_mV']*amps,tol=2e-7)
                require(0<d['load_weighted_mV']<=d['worst_mV'] and
                        0<=d['kcl_max_A']<1e-9 and
                        amps*1e3/(nx*ny)<=d['peak_source_mA']<=amps*1e3 and
                        0<d['peak_via_array_mA']<=amps*1e3 and
                        0<d['peak_metal_mA']<=amps*1e3,'invalid IR or current')
    require(obj['combined']==envelope(obj['rails']),'inconsistent sensitivity')
    return True


if __name__=='__main__':
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--directory',type=Path)
    parser.add_argument('--local',action='store_true')
    parser.add_argument('--lef',type=Path,default=grid.LEF)
    parser.add_argument('--tech',type=Path,default=TECH)
    parser.add_argument('--verify',action='store_true')
    args = parser.parse_args()
    target = OUT/('silicon_local_grid_ir.json' if args.local else 'silicon_grid_ir.json')
    obj = json.loads(target.read_text()) if args.verify else analyze(args.directory,args.lef,args.tech,args.local)
    verify_grid_ir(obj,args.local)
    for plan,r in obj['combined'].items():
        print(plan,'SRAM-only mV',r['sram_tt_mV'],'60 mV limit A',r['max_A_at_budget'])
    if not args.verify:
        write(target,obj)
