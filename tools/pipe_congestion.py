"""Map SG13G2 route guides to the full OpenDB congestion grid with physical pin attribution."""
from argparse import ArgumentParser
from array import array
from collections import Counter,defaultdict
from decimal import Decimal
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys


def dump_grid():
    """Executed in an isolated OpenROAD Python process for one layer."""
    import ctypes
    from openroad import Design,Tech
    tech=Tech()
    design=Design(tech)
    design.readDb(os.environ['PIPE_DB'])
    grid=design.getBlock().getGCellGrid()
    layer=tech.getTech().findLayer(os.environ['PIPE_METAL'])
    x,y=grid.getGridX(),grid.getGridY()
    if list(x)!=list(range(0,len(x)*6300,6300)) or list(y)!=list(range(0,len(y)*6300,6300)):
        raise ValueError('unexpected gcell pitch')
    probe=grid.getUsage(layer,0,0)
    if isinstance(probe,int):
        value=int
    else:
        # OpenROAD 2024 SWIG packs a copy of uint8_t as a typed pointer.
        # It exposes no destructor for that type. Limit its lifetime to this layer.
        if type(probe).__name__!='SwigPyObject' or "type 'uint8_t *'" not in str(probe):
            raise TypeError('unsupported OpenDB binding')
        probe.own(False)
        def value(p):
            p.own(False)
            return ctypes.c_uint8.from_address(int(p)).value
    data=bytearray()
    for i in range(len(x)):
        for j in range(len(y)):
            data.append(value(grid.getUsage(layer,i,j)))
            data.append(value(grid.getCapacity(layer,i,j)))
    Path(os.environ['PIPE_BIN']).write_bytes(data)


if __name__=='__main__' and os.environ.get('PIPE_GRID_CHILD')=='yes':
    dump_grid()
    sys.exit(0)

import numpy as np
from .shared_common import ROOT,OUT,digest,write
from .silicon_links import read

ROAD=ROOT/'build/physical07/local'
SIL=ROOT/'build/silicon'
PIPE=ROOT/'build/pipe'
TARGET=OUT/'pipe_congestion.json'
HTML=OUT/'pipe_congestion.html'
TILE=32
STEP=6300
REGIONS=['open','A','W','PE','L','rim']
RIM=50400
GROUPS=['A','Ain','W','Win','O','ctrl','clk','rest']
METAL=['Metal2','Metal3','Metal4','Metal5']
CASES={'local':(SIL/'local',SIL/'local','initial.log','fabric.guide'),
       'refined':(SIL/'refined',SIL/'local','refined.log','fabric.guide'),
       'fabric':(PIPE/'fabric',PIPE/'fabric','route.log','fabric.guide'),
       'lane':(PIPE/'lane',PIPE/'lane','route.log','lane.guide')}


def require(check,reason):
    if not check:
        raise ValueError(reason)


def export_db(road,odb,metal,target):
    env=dict(os.environ,PIPE_GRID_CHILD='yes',PIPE_DB=str(odb),PIPE_METAL=metal,PIPE_BIN=str(target))
    if road.is_relative_to(ROAD):
        env['LD_LIBRARY_PATH']=str(ROAD/'opt/or-tools/lib')+':'+str(ROAD/'usr/lib/x86_64-linux-gnu')
    proc=subprocess.run([road,'-python','-threads','1','-no_init','-no_splash','-exit',Path(__file__).resolve()],
                        env=env,capture_output=True,text=True)
    require(proc.returncode==0 and target.exists(),proc.stderr[-500:]+proc.stdout[-500:])


def block_shapes(placed,lef):
    sizes={v['top']:v['lef_nm'][2:] for v in json.loads((OUT/'silicon_capacity.json').read_text())['catalog'].values()}
    name,=re.findall(r'(?m)^MACRO (\w+)$',lef.read_text())
    size,=re.findall(r'(?m)^\s*SIZE ([\d.]+) BY ([\d.]+) ;',lef.read_text())
    sizes[name]=[int(Decimal(s)*1000) for s in size]
    shapes=[]
    with placed.open() as fp:
        head=''.join(next(fp) for _ in range(6))
        require('UNITS DISTANCE MICRONS 1000 ;' in head,'unexpected DBU')
        dx,dy=map(int,re.search(r'DIEAREA \( 0 0 \) \( (\d+) (\d+) \)',head).groups())
        for line in fp:
            if line.startswith('END COMPONENTS'):break
            if not line.startswith('    - '):continue
            cell=line.split(maxsplit=3)[2]
            if cell not in sizes:continue
            m=re.fullmatch(r'- (\S+) (\S+) \+ FIXED \( (\d+) (\d+) \) (N|FS|S|FN) ;',line.strip())
            require(m,'nonfixed partition')
            inst,_,x,y,orient=m.groups()
            kind=('PE' if cell=='ick_projection' else 'L' if cell=='ick_pipe_lane' else
                  'A' if '256x64' in cell else 'W')
            shapes.append([inst.replace('\\',''),kind,int(x),int(y),*sizes[cell],orient])
    return dict(die_nm=[dx,dy],blocks=shapes)


def endpoint(pin,cell,part):
    terminal=pin.split('/')[-1]
    base=terminal.split('[')[0]
    port='/' not in pin
    if base in ('CLK','A_CLK','clk','GCLK'):return 'clk'
    if port or cell=='ick_pipe_lane':
        if base in ('a_data','a_scale'):
            return 'Ain' if port and part!='lane' else 'A'
        if base in ('w_data','w_scale'):return 'Win'
        if base in ('out_data','data'):return 'O'
        if base in ('acts','act_scales','rd_data','rd_scale','a_bus','bus','source'):return 'A'
        return 'ctrl'
    if cell=='ick_projection':
        if base in ('acts','act_scales'):return 'A'
        if base in ('weights','weight_scale'):return 'W'
        if base in ('out_data','data'):return 'O'
    if cell.startswith('RM_IHPSG13_') and base=='A_DOUT':
        return 'A' if '256x64' in cell else 'W'
    return None


def classify(placed,part,aliases=None,hold=None):
    cells,pins=read(placed)
    joins={}
    for name,cell in cells.items():
        if (cell.startswith('sg13g2_buf_') or cell=='sg13g2_dlygate4sd3_1') and name+'/X' in pins:
            if hold is not None and re.fullmatch(r'hold\d+',name):
                hold.update((pins[name+'/X'],pins[name+'/A']))
            joins[pins[name+'/X']]=pins[name+'/A']
    def driver(n):
        path=[]
        while n in joins:
            path.append(n)
            require(len(path)<512,'buffer loop')
            n=joins[n]
        for item in path:joins[item]=n
        return n
    names=set(pins.values())
    roots={n:driver(n) for n in names}
    labels=defaultdict(set)
    for pin,n in pins.items():
        key=endpoint(pin,cells.get(pin.partition('/')[0],''),part)
        if key:labels[roots[n]].add(key)
        if aliases is not None and key:
            # Prefer a public I/O name over a macro pin on the same buffer tree.
            priority=(int('/' in pin),pin)
            aliases[roots[n]]=min(aliases.get(roots[n],priority),priority)
    for n,root in roots.items():
        if re.search(r'store\.bank\[\d+\]\.page\[\d+\]\.response\[',n.replace('\\','')):
            labels[root].add('W')
    for keys in labels.values():
        if len(keys)>1:keys.discard('ctrl')
        require(len(keys)==1,f'ambiguous data classes {keys}')
    simple={k:next(iter(v)) for k,v in labels.items()}
    if aliases is not None:
        for n,root in roots.items():
            if n!=root:aliases[n]=aliases.get(root,(2,root))
        for n in names:aliases[n]=aliases.get(n,(2,n))[1].replace('\\','')
    return {n:GROUPS.index(simple.get(root,'rest')) for n,root in roots.items()}


def routing(log):
    rows=re.findall(r'^(Metal\d+|Total)\s+(\d+)\s+(\d+)\s+[\d.]+%\s+(\d+) */ *(\d+) */ *(\d+)',log,re.M)
    layer={l:dict(resources=int(c),usage=int(u),peak_h=int(h),peak_v=int(v),overflow=int(o))
           for l,c,u,h,v,o in rows}
    require(set(layer)==set(METAL+['Metal1','Total']),'expected M1-M5')
    return dict(layers=layer,wire_um=int(re.findall(r'Total wirelength: (\d+) um',log)[-1]),
                nets=int(re.findall(r'Routed nets: (\d+)',log)[-1]),
                macros=int(re.findall(r'Macros: (\d+)',log)[-1]))


def guides(path,mapping,shape,nets=None):
    """Sparse preferred-direction intervals. One-tile boxes introduce no edge."""
    lines={m:[array('i') for _ in GROUPS] for m in METAL}
    names=set()
    if nets is not None:
        nets.update({m:[[] for _ in GROUPS] for m in METAL})
    with path.open() as fp:
        for line in fp:
            if not line[0].isdigit():
                if line[0] in '()':continue
                name=line.strip()
                require(name in mapping and name not in names,'unmatched guide '+name)
                names.add(name)
                k=mapping[name]
                continue
            a,b,c,d,metal=line.split()
            if metal=='Metal1':continue
            x,y=int(a)//STEP,int(b)//STEP
            u,v=int(c)//STEP-1,int(d)//STEP-1
            require(0<=x<=u<shape[0] and 0<=y<=v<shape[1],'invalid guide box')
            horizontal=metal in ('Metal3','Metal5')
            if (u>x if horizontal else v>y):
                lines[metal][k].extend((x,y,u if horizontal else v))
                if nets is not None:nets[metal][k].append(name)
    return lines,len(names)


def demand(rows,shape,axis):
    data=np.zeros(shape,np.int16)
    x,y,end=np.asarray(rows).reshape(-1,3).T
    np.add.at(data,(x,y),1)
    np.add.at(data,(end,y) if axis==0 else (x,end),-1)
    np.cumsum(data,axis=axis,dtype=np.int16,out=data)
    return data


def bins(a):
    return np.add.reduceat(a,np.arange(0,a.shape[0],TILE),axis=0)


def grouped(a):
    return dict(zip(GROUPS,map(int,a),strict=True))


def regions(layout,shape,axis):
    # Physical centre of each preferred-direction edge in nm.
    coords=[]
    for k,w in enumerate(shape):
        v=np.arange(w)*STEP
        v[-1]=(v[-1]+layout['die_nm'][k])//2-STEP//2
        coords.append(v+(STEP if axis==k else STEP//2))
    area=np.zeros(shape,np.uint8)
    ids=np.zeros(shape,np.int16)
    for margin in (RIM,0):
        for index,(_,kind,x,y,w,h,_) in enumerate(layout['blocks'],1):
            x0,x1=coords[0].searchsorted([x-margin,x+w+margin])
            y0,y1=coords[1].searchsorted([y-margin,y+h+margin])
            area[x0:x1,y0:y1]=REGIONS.index('rim' if margin else kind)
            if not margin:ids[x0:x1,y0:y1]=index
    return area,ids


def analyze_layer(odb,rows,shape,axis,spatial,grid,profile,overcuts,area,ids=None,nets=None,aliases=None,hold=None):
    raw=np.fromfile(odb,dtype=np.uint8).reshape((*shape,2))
    used,capacity=raw[:,:,0].astype(np.int16),raw[:,:,1].astype(np.int16)
    overflow=np.maximum(used-capacity,0)
    total=np.zeros(shape,np.int16)
    track=[]
    for j,r in enumerate(rows):
        data=demand(r,shape,axis)
        total+=data
        links=data.sum(axis=1-axis)
        profile[:,j]+=links
        track.append(links.sum())
    known=np.minimum(total,overflow)
    ratio=np.divide(known,total,out=np.zeros(shape,float),where=total>0)
    share=[]
    peaks,hold_share=Counter(),Counter()
    if nets is not None:
        prefix=np.cumsum(ratio,axis=axis)
    def by_region(data):
        return np.bincount(area.ravel(),weights=data.ravel(),minlength=len(REGIONS))
    attribution={key:dict(overflow=int(n),pressure={}) for key,n in zip(REGIONS,by_region(overflow),strict=True)}
    for j,r in enumerate(rows):
        pieces=demand(r,shape,axis)*ratio
        if nets is not None:
            x,y,end=np.asarray(r).reshape(-1,3).T
            stopping=prefix[end-1,y] if axis==0 else prefix[x,end-1]
            weights=stopping-prefix[x,y]+ratio[x,y]
            require(abs(weights.sum()-pieces.sum())<1e-4,'net accounting')
            for idx in np.flatnonzero(weights>1e-7):
                net=nets[j][idx]
                peaks[GROUPS[j],aliases[net]]+=float(weights[idx])
                if net in hold:hold_share[GROUPS[j]]+=float(weights[idx])
        for key,v in zip(REGIONS,by_region(pieces),strict=True):
            attribution[key]['pressure'][GROUPS[j]]=round(float(v),4)
        tiled=bins(bins(pieces).T)
        spatial[:,:,j]+=tiled
        share.append(round(float(pieces.sum()),5))
    overcuts+=overflow.sum(axis=1-axis)
    grid+=bins(bins(overflow).T)
    by_block=[] if ids is None else np.bincount(ids.ravel(),weights=overflow.ravel()).astype(int).tolist()[1:]
    highest=[dict(group=k,pin=n,share=round(v,4)) for (k,n),v in sorted(
        peaks.items(),key=lambda r:(-r[1],r[0]))[:12]]
    return dict(guide=grouped(track),regions=attribution,block_overflow=by_block,hot_pins=highest,
                touching_hold={k:round(hold_share[k],4) for k in GROUPS},pressure=dict(zip(GROUPS,share,strict=True)),
                primary_overflow=int(overflow.sum()),unassigned=int((overflow-known).sum()),
                usage_deficit=int(np.maximum(total-used,0).sum()),overfull_edges=int((overflow>0).sum()),
                blocked_grid_proxy=int(np.maximum(used-total,0).sum()),raw_capacity=int(capacity.sum()))


def direction(guide,layout,axis,shape,raw,nets,aliases,hold):
    area,ids=regions(layout,shape,axis)
    size=tuple((s+TILE-1)//TILE for s in reversed(shape))
    spatial=np.zeros((*size,len(GROUPS)))
    over=np.zeros(size,np.int64)
    prof=np.zeros((shape[axis],len(GROUPS)),np.int64)
    overcuts=np.zeros(shape[axis],np.int64)
    levels={}
    for layer in (('Metal3','Metal5') if axis==0 else ('Metal2','Metal4')):
        levels[layer]=analyze_layer(raw/(layer+'.bin'),guide[layer],shape,axis,spatial,over,prof,overcuts,area,ids,nets[layer],aliases,hold)
    def detail(i):
        return dict(cut_nm=(int(i)+1)*STEP,demand=grouped(prof[i]),overflow=int(overcuts[i]))
    samples=bins(prof)
    n=np.minimum(TILE,shape[axis]-np.arange(0,shape[axis],TILE))
    # Highest demand vs highest overflow are distinct cuts.
    hotspots=[]
    for idx in np.argsort(-over.ravel(),kind='stable')[:8]:
        y,x=map(int,np.unravel_index(idx,size))
        if not over[y,x]:break
        hotspots.append(dict(tile=[x,y],overflow=int(over[y,x]),pressure=dict(
            zip(GROUPS,[round(float(a),3) for a in spatial[y,x]],strict=True))))
    return dict(layers=levels,heat=over.tolist(),hotspots=hotspots,
                slices=samples.tolist(),edges_per_slice=n.tolist(),
                peak_demand=detail(np.argmax(prof.sum(axis=1))),peak_over=detail(np.argmax(overcuts)),
                quarter=[detail(round(k*shape[axis]/4)-1) for k in (1,2,3)])


def inspect(part,road,export=True):
    folder,layout,log_name,guide_name=CASES[part]
    odb=folder/'global.odb'
    raw=PIPE/'congestion'/part
    raw.mkdir(parents=True,exist_ok=True)
    placed,lef=layout/'placed.def',layout/'partition.lef'
    source=[placed,lef,folder/log_name,folder/guide_name,odb]
    require(all(p.is_file() and p.stat().st_size for p in source),f'incomplete design {part}')
    if export:
        for m in METAL:
            print('OpenDB',part,m,flush=True)
            export_db(road,odb,m,raw/(m+'.bin'))
    rec=block_shapes(placed,lef)
    shape=tuple(s//STEP for s in rec['die_nm'])
    rec['grt']=routing((folder/log_name).read_text())
    aliases,nets,hold={},{},set()
    labels=classify(placed,part,aliases,hold)
    line,n=guides(folder/guide_name,labels,shape,nets)
    rec.update(guide_count=n,shape=list(shape),inputs={p.name:digest(p) for p in source})
    for axis,d in enumerate(['H','V']):
        rec[d]=direction(line,rec,axis,shape,raw,nets,aliases,hold)
    return rec


def summary(rec):
    aggregate={}
    for key,dirs in [('H','H'),('V','V'),('all','HV')]:
        layers=[r for d in dirs for r in rec[d]['layers'].values()]
        guide={g:sum(z['guide'][g] for z in layers) for g in GROUPS}
        pressure={g:round(sum(z['pressure'][g] for z in layers),5) for g in GROUPS}
        over=sum(z['primary_overflow'] for z in layers)
        aggregate[key]=dict(guide=guide,pressure=pressure,primary_overflow=over,
                            unassigned=sum(z['unassigned'] for z in layers))
    gt=rec['grt']['layers']['Total']
    totals=aggregate['all']
    aggregate.update(log_overflow=gt['overflow'],overflow_gap=gt['overflow']-totals['primary_overflow'],
                     demand_gap=gt['usage']-sum(totals['guide'].values()))
    return aggregate


def references():
    sources=[Path(__file__),ROOT/'tools/silicon_links.py',OUT/'silicon_capacity.json']
    return {p.name:digest(p) for p in sources}


def check_case(rec):
    g=rec['grt']
    require(g['nets']==rec['guide_count'] and g['macros']==len(rec['blocks']),'bad guide/macro count')
    require(len({b[0] for b in rec['blocks']})==len(rec['blocks']),'duplicate macro')
    for entry in rec['blocks']:
        name,kind,x,y,w,h,orientation=entry
        require(kind in ('A','PE','L','W') and orientation in ('N','FS','S','FN') and
                0<=x<x+w<=rec['die_nm'][0] and 0<=y<y+h<=rec['die_nm'][1],'bad physical block')
    require(rec['shape']==[s//STEP for s in rec['die_nm']],'grid size')
    table=g['layers']
    for k in ['usage','overflow','resources']:
        require(table['Total'][k]==sum(table[l][k] for l in METAL),'route report '+k)
    width,height=[(s+TILE-1)//TILE for s in rec['shape']]
    for i,d in enumerate('HV'):
        section=rec[d]
        layers=section['layers']
        require(set(layers)==set((METAL[1::2],METAL[::2])[i]),'direction convention')
        for l,data in layers.items():
            share=data['pressure']
            q=data['primary_overflow']
            require(set(share)==set(data['guide'])==set(GROUPS) and
                    all(0<=share[k]<=data['guide'][k]+.001 for k in GROUPS) and
                    abs(sum(share.values())+data['unassigned']-q)<.001,'pressure conservation')
            require(0<=data['overfull_edges']<=q and data['usage_deficit']==0 and
                    q<=table[l]['overflow'] and sum(data['guide'].values())<=table[l]['usage'],
                    'guide and grid do not match '+l)
            require(all(0<=data['touching_hold'][g]<=share[g]+.001 for g in GROUPS),'hold net accounting')
            peaks=data['hot_pins']
            require(len(peaks)<=12 and all(t['group'] in GROUPS and t['pin'] and
                    0<=t['share']<=share[t['group']]+.001 for t in peaks),'invalid pin ranking')
            require(all(x['share']>=y['share'] for x,y in zip(peaks,peaks[1:])),'unsorted pin ranking')
            regions=data['regions']
            require(set(regions)==set(REGIONS) and sum(v['overflow'] for v in regions.values())==q,
                    'region accounting')
            require(len(data['block_overflow'])==len(rec['blocks']),'block count')
            for kind in ['A','W','L','PE']:
                require(sum(n for n,b in zip(data['block_overflow'],rec['blocks'],strict=True)
                            if b[1]==kind)==regions[kind]['overflow'],'block accounting')
            for k in GROUPS:
                require(abs(sum(z['pressure'][k] for z in regions.values())-share[k])<.001,
                        'pressure by region')
        cells=section['heat']
        require(len(cells)==height and all(len(row)==width and min(row)>=0 for row in cells) and
                sum(map(sum,cells))==sum(z['primary_overflow'] for z in layers.values()),'heat map')
        hot=section['hotspots']
        require([v['overflow'] for v in hot]==sorted([z for row in cells for z in row if z],reverse=True)[:8],
                'hotspot ranking')
        for item in hot:
            x,y=item['tile']
            require(cells[y][x]==item['overflow'] and
                    sum(item['pressure'].values())<=item['overflow']+.005,'hotspot')
        n=rec['shape'][i]
        require(section['edges_per_slice']==[min(TILE,n-k) for k in range(0,n,TILE)] and
                len(section['slices'])==len(section['edges_per_slice']),'cut spacing')
        for j,k in enumerate(GROUPS):
            require(sum(p[j] for p in section['slices'])==sum(a['guide'][k] for a in layers.values()),
                    'cut accounting')
        peak=section['peak_demand']
        for c in [*section['quarter'],peak,section['peak_over']]:
            require(0<c['cut_nm']<=n*STEP and c['cut_nm']%STEP==0 and
                    sum(c['demand'].values())<=sum(peak['demand'].values()) and
                    0<=c['overflow']<=section['peak_over']['overflow'],'cut peak')
    require(rec['summary']==summary(rec),'totals')
    return True


def verify_congestion(r):
    require(r['sources']==references() and r['groups']==GROUPS and not r['signoff'] and
            r['tile']==TILE and r['pitch_nm']==STEP and r['rim_nm']==RIM,'stale analysis')
    cases=r['designs']
    require(set(cases)==set(CASES),'incomplete designs')
    for key,rec in cases.items():
        check_case(rec)
        expect={'fabric':dict(L=8,A=20),'lane':dict(PE=2,W=10)}.get(key,dict(A=20,PE=16,W=80))
        require(Counter(b[1] for b in rec['blocks'])==expect,'wrong macro mix '+key)
        require(set(rec['inputs'])=={'placed.def','partition.lef','global.odb',*CASES[key][2:]} and
                all(re.fullmatch('[0-9a-f]{64}',s) for s in rec['inputs'].values()),'input hash')
    require(cases['local']['inputs']['placed.def']==cases['refined']['inputs']['placed.def'],
            'v0.8 placement changed')
    return True


PAGE=r'''<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>ICK · 布线阻塞诊断</title>
<style>
*{box-sizing:border-box}
body{margin:0;background:#09131e;color:#e6f0f6;font:15px/1.55 system-ui,sans-serif}
main{max-width:1440px;margin:auto;padding:3vw}
header,.row,.controls{display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px}
h1,h2,p{margin:0}h1{font-size:clamp(26px,3vw,38px);font-weight:600;letter-spacing:.06em}h2{font-size:16px}
p,small,footer{color:#9aafc2}small{letter-spacing:.07em}
select,button{font:inherit;color:#d6e3f1;padding:7px 12px;border-radius:6px;border:1px solid #37536b;background:#13273b;cursor:pointer}
button.on{color:#071a21;background:#68deca;border-color:#68deca}button:focus,select:focus{outline:2px solid #f3ca74}
.cols{display:grid;grid-template-columns:minmax(0,1fr) 310px;gap:18px;margin:18px 0}
section,aside{background:#101f30;border:1px solid #273d52;border-radius:12px;padding:18px}
b,.mono,output{font:15px/1.5 ui-monospace,monospace;font-variant-numeric:tabular-nums}
.metric b{display:block;font-size:24px;color:#dffbf7}.metric{margin-bottom:12px}
hr{border:0;border-top:1px solid #30445a;margin:16px 0}
i{display:inline-block;width:10px;height:10px;border-radius:2px;margin-right:6px}
svg{display:block;width:100%;overflow:visible}#map{margin:16px auto;max-height:70vh;touch-action:manipulation}
svg text{font:14px ui-monospace,monospace;fill:#adc3d5;pointer-events:none}
.key{display:flex;flex-wrap:wrap;gap:5px 16px;font-size:13px}
output{color:#80ebd7}#pins{overflow-wrap:anywhere;font-size:12px}#inspect{min-height:3.5em;padding:8px 12px;background:#0b1723;border-radius:8px;font-size:13px}
.track{height:5px;background:#243b50;border-radius:3px;margin:4px 0 10px}.track div{height:5px;border-radius:3px}
footer{font-size:13px}#scale{display:inline-block;height:10px;width:80px;background:linear-gradient(90deg,#101d2b,#643358,#d95e48,#ffdf6a)}
@media(max-width:920px){.cols{grid-template-columns:1fr}main{padding:14px}.controls{margin-top:8px}section,aside{padding:13px}}
</style><main><header><div><small>ICK　/　SG13G2　·　GLOBAL ROUTING</small>
<h1>布线阻塞诊断</h1><p>在实际宏轮廓上查看全芯片网格，按方向追踪拥塞来源。</p></div>
<div class="controls"><select id="case" aria-label="选择版图">
<option value="local">v0.8　初次布线</option><option value="refined">v0.8　迭代布线</option>
<option value="fabric" selected>v0.9　八簇顶层</option><option value="lane">v0.9　单簇内部</option></select>
<button data-d="all" class="on">合并</button><button data-d="H">横向</button><button data-d="V">纵向</button></div></header>
<div class="cols"><section><div class="row"><h2>主方向超额热图</h2>
<div>0　<span id="scale"></span>　<output id="max"></output></div></div>
<svg id="map" role="img" aria-label="阻塞热图，原点位于左下角"></svg>
<div class="row"><div class="key" id="blocks"></div><small>坐标 mm · 每片 201.6 µm · 平方根色阶</small></div>
<hr><div id="inspect"></div><hr>
<div class="row"><h2 id="ctitle"></h2><small id="peak"></small></div>
<svg id="cut" viewBox="0 0 1040 196" role="img" aria-label="跨切面流量"></svg>
<p>柱高为每片区内切面的平均导引跨越次数。分叉和绕行会产生重复跨越。</p>
</section><aside><div class="metric"><small>GRT 全部方向总超额</small><b id="grt"></b></div>
<div class="metric"><small>所选主方向网格超额</small><b id="sum"></b></div>
<div class="metric"><small>所选主方向导引需求</small><b id="demand"></b></div>
<hr><h2>超额分摊</h2><p style="margin-bottom:14px">按过载格点内各类网的通过次数分摊。</p>
<div id="bars"></div><p id="rest"></p><hr><h2>分摊最高的连接</h2><div id="pins" class="mono"></div><hr><p id="coverage"></p></aside></div>
<footer>GRT 总超额来自最终日志。热图覆盖完整 OpenDB 网格，按金属层首选方向求正超额后汇总。不同视图按各自峰值着色。网组分摊反映布线重叠程度，无法预测删除某组网之后的布线结果。顶层视图不含簇内走线。当前数据仅限全局布线。</footer></main>
<script type="application/json" id="data">__REPORT__</script>
<script>
const R=JSON.parse(document.getElementById("data").textContent), $=id=>document.getElementById(id);
const labels=['激活读取与广播','激活装载','权重读取','权重装载','输出数据','外部控制与标签','时钟','其余内部网'];
const colors=['#4fe1c0','#337e86','#f6b66a','#c57550','#87a6ff','#e482b4','#e6df8c','#8393a5'];
const macro={A:['激活 SRAM','#45cbb2'],W:['权重 SRAM','#d69b54'],PE:['投影分区','#8ca9fb'],L:['簇分区','#b7acf7']};
const num=n=>Math.round(n).toLocaleString('en-US'),add=a=>a.reduce((x,y)=>x+y,0),val=o=>add(Object.values(o));
const show=(id,v)=>$(id).textContent=v, keys=R.groups;
function node(parent,name,attr,text){
 let item=document.createElementNS('http://www.w3.org/2000/svg',name);
 Object.entries(attr).forEach(([k,v])=>item.setAttribute(k,v));
 if(text!=null)item.textContent=text;parent.appendChild(item);return item
}
function shade(n,top){
 const c=[[16,29,43],[100,51,88],[217,94,72],[255,223,106]],q=3*Math.sqrt(n/Math.max(1,top)),i=Math.min(2,Math.floor(q));
 return 'rgb('+c[i].map((a,j)=>Math.round(a+(q-i)*(c[i+1][j]-a))).join(',')+')'
}
let dir='all';
function draw(){
 const r=R.designs[$('case').value],s=r.summary[dir],over=s.primary_overflow;
 const dirs=dir==='all'?['H','V']:[dir], map=$('map'),W=1000,H=W*r.die_nm[1]/r.die_nm[0],sc=W/r.die_nm[0],unit=sc*R.tile*R.pitch_nm;
 const mm=x=>(x/sc/1e6).toFixed(2);
 map.setAttribute('viewBox',[-50,-10,W+62,H+48].join(' '));map.replaceChildren();
 const heat=r.H.heat.map((row,y)=>row.map((_,x)=>add(dirs.map(k=>r[k].heat[y][x])))),mx=Math.max(...heat.flat());
 show('max',num(mx));show('sum',num(over));show('demand',num(val(s.guide)));show('grt',num(r.summary.log_overflow));
 const layers=dirs.flatMap(d=>Object.entries(r[d].layers));
 const hold=add(layers.map(([_,l])=>val(l.touching_hold)));
 show('rest','未分摊 '+num(s.unassigned)+' 格。触及保持时间修补单元的连接已计入上方各组，共分摊 '+num(hold)+' 格。');
 const hits=layers.flatMap(([l,row])=>row.hot_pins.map(h=>[l,h])).sort((a,b)=>b[1].share-a[1].share);
 $('pins').replaceChildren();
 hits.slice(0,4).forEach(([l,h])=>{
  const box=document.createElement('div');box.textContent=l+' · '+h.pin+'　'+num(h.share);$('pins').appendChild(box)
 });
 show('coverage','完整网格 '+r.shape.join(' × ')+'。所有首选方向与 GRT 总超额相差 '+num(r.summary.overflow_gap)+' 格。');
 const box=node(map,'g',{});node(map,'rect',{width:W,height:H,fill:'none',stroke:'#67839a'});
 heat.forEach((row,y)=>row.forEach((n,x)=>{
   const left=unit*x,top=Math.max(0,H-unit*(y+1));
   node(box,'rect',{x:left,y:top,width:Math.min(unit,W-left)+.1,height:H-unit*y-top+.1,fill:shade(n,mx)});
 }));
 for(const [name,k,x,y,w,h] of r.blocks){
  node(map,'rect',{x:x*sc,y:H-(y+h)*sc,width:w*sc,height:h*sc,fill:'none',stroke:macro[k][1],'stroke-width':1.2,opacity:.9})
 }
 const tick=1000000*sc;
 for(let x=0;x<W;x+=tick)node(map,'text',{x,y:H+24,'text-anchor':'middle'},Math.round(x/tick));
 for(let y=0;y<H;y+=tick)node(map,'text',{x:-10,y:H-y+6,'text-anchor':'end'},Math.round(y/tick));
 $('blocks').innerHTML=Object.keys(macro).filter(k=>r.blocks.some(b=>b[1]===k)).map(k=>'<span><i style="background:'+macro[k][1]+'"></i>'+macro[k][0]+'</span>').join('');
 const mark=node(map,'rect',{fill:'none',stroke:'white','stroke-width':1.5});
 function point(x,y){
   let i=Math.floor(x/unit),j=Math.floor(y/unit);
   if(x<0||x>=W||y<0||y>=H)return;
   const bi=r.blocks.findIndex(b=>x>=sc*b[2]&&x<sc*(b[2]+b[4])&&y>=sc*b[3]&&y<sc*(b[3]+b[5]));
   const name=bi<0?'通道':r.blocks[bi][0]+' 整块超额 '+num(add(layers.map(([_,l])=>l.block_overflow[bi])));
   const bottom=unit*j;
   mark.setAttribute('x',unit*i);mark.setAttribute('y',Math.max(0,H-unit*(j+1)));
   mark.setAttribute('width',Math.min(unit,W-unit*i));mark.setAttribute('height',Math.min(unit,H-bottom));
   show('inspect',mm(x)+' mm, '+mm(y)+' mm　·　'+name+'　·　所在片区超额 '+num(heat[j][i])+'　·　横 '+num(r.H.heat[j][i])+' / 纵 '+num(r.V.heat[j][i]))
 }
 map.onpointermove=e=>{let p=new DOMPoint(e.clientX,e.clientY).matrixTransform(map.getScreenCTM().inverse());point(p.x,H-p.y)};
 const index=heat.flat().indexOf(mx);point(Math.min(W-.01,(index%heat[0].length+.5)*unit),Math.min(H-.01,(Math.floor(index/heat[0].length)+.5)*unit));
 $('bars').innerHTML=keys.map((k,i)=>[s.pressure[k],i]).sort((a,b)=>b[0]-a[0]).map(([n,i])=>{
   const p=100*n/Math.max(1,over),col=colors[i];
   return '<div class="row"><span><i style="background:'+col+'"></i>'+labels[i]+'</span><b>'+p.toFixed(1)+'%</b></div><div class="track"><div style="width:'+p+'%;background:'+col+'"></div></div>'
 }).join('');
 const axis=dir==='V'?'V':'H',d=r[axis],peak=d.peak_demand;
 show('ctitle',axis==='H'?'横向走线穿过各 X 切面':'纵向走线穿过各 Y 切面');
 show('peak','单切面最大 '+num(val(peak.demand))+' 次 · '+(peak.cut_nm/1e6).toFixed(3)+' mm');
 const chart=$('cut'), dx=976/d.slices.length;chart.replaceChildren();
 const values=d.slices.map((arr,i)=>arr.map(n=>n/d.edges_per_slice[i])),top=Math.max(1,...values.map(add));
 values.forEach((row,i)=>{
   let y=164;
   row.forEach((n,j)=>{let h=150*n/top;y-=h;
     let item=node(chart,'rect',{x:54+i*dx,y,width:dx-1,height:h,fill:colors[j]});
     node(item,'title',{},labels[j]+' '+num(n))
   })
 });
 node(chart,'text',{x:46,y:20,'text-anchor':'end'},num(top));
 node(chart,'text',{x:46,y:164,'text-anchor':'end'},'0');
 for(let i=0;i<=4;i++)node(chart,'text',{x:54+976*i/4,y:189,'text-anchor':i===4?'end':'middle'},(r.die_nm[axis==='H'?0:1]*i/4e6).toFixed(2)+' mm')
}
$('case').onchange=draw;document.querySelectorAll('button').forEach(b=>b.onclick=()=>{
 dir=b.dataset.d;document.querySelectorAll('button').forEach(c=>c.classList.toggle('on',c===b));draw()
});draw();
</script></html>'''


def render(report):
    return PAGE.replace('__REPORT__',json.dumps(report,separators=(',',':')).replace('<','\\u003c'))


def run(road):
    cases={}
    for part in CASES:
        rec=inspect(part,road)
        rec['summary']=summary(rec)
        check_case(rec)
        cases[part]=rec
    return dict(sources=references(),designs=cases,groups=GROUPS,tile=TILE,pitch_nm=STEP,rim_nm=RIM,signoff=False)


if __name__=='__main__':
    parser=ArgumentParser(description=__doc__)
    parser.add_argument('--openroad',type=Path,default=ROAD/'usr/bin/openroad')
    parser.add_argument('--verify',action='store_true')
    args=parser.parse_args()
    obj=json.loads(TARGET.read_text()) if args.verify else run(Path(shutil.which(str(args.openroad)) or args.openroad).resolve())
    verify_congestion(obj)
    if args.verify:
        require(HTML.read_text()==render(obj),'stale heatmap')
    else:
        write(TARGET,obj)
        HTML.write_text(render(obj))
    for k,rec in obj['designs'].items():
        print(k,rec['summary']['log_overflow'],rec['summary']['all']['primary_overflow'])
