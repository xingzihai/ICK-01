"""Reposition the two buffered command trees without changing cells or nets."""
import re, os, json, subprocess, argparse
from pathlib import Path
from collections import defaultdict
import numpy as np
from .pipe_flow import BUILD, ROOT, OUT, CON, SC, SR, LOCAL, PVT, digest, write, require, routing, field
from .silicon_links import compare,read

DIR=BUILD/'relay'
BASE=BUILD/'fabric'


def plan():
    d=BASE/'placed.def'
    cells,pins=read(d)
    xy={k.replace(chr(92),''):np.array([int(x)/1000,int(y)/1000])
        for k,x,y in re.findall(r'^    - (\S+) \S+ .*?\+ (?:PLACED|FIXED) \( (\d+) (\d+) \)',d.read_text(),re.M)}
    users=defaultdict(list)
    for k,w in pins.items():
        if '/' in k: users[w].append(k.split('/')[0])
    drivers={'_10299_':'X','_10745_':'Y'}
    for k in drivers:
        require(cells[k] in ('sg13g2_and2_2','sg13g2_nand2_2'),'command root changed')
    adj=defaultdict(set)
    frontier=list(drivers)
    movable=set()
    while frontier:
        inst=frontier.pop()
        wire=pins[inst+'/'+drivers.get(inst,'X')]
        for dst in users[wire]:
            if dst==inst: continue
            adj[dst].add(inst)
            adj[inst].add(dst)
            if cells[dst].startswith('sg13g2_buf_') and dst not in movable:
                movable.add(dst)
                frontier.append(dst)
    require({f'wire{i}' for i in [378,399,499,501,515,616]}<=movable,'lost traversals')
    seq=sorted(movable)
    index={n:k for k,n in enumerate(seq)}
    # With fixed endpoints, equalize buffer spacings along each tree.
    matrix=np.zeros((len(seq),len(seq)))
    rhs=np.zeros((len(seq),2))
    for i,k in enumerate(seq):
        matrix[i,i]=len(adj[k])
        for j in sorted(adj[k]):
            if j in movable: matrix[i,index[j]]=-1
            else:
                require(cells[j].startswith('sg13g2_'),'nonstandard leaf '+j)
                rhs[i]+=xy[j]
    coords=np.linalg.solve(matrix,rhs)
    coords[:,1]=np.clip(coords[:,1],3160,3800)
    return ''.join(f'{name} {round(x*1000)} {round(y*1000)}\n' for name,(x,y) in zip(seq,coords,strict=True))


def run(road):
    DIR.mkdir(parents=True,exist_ok=True)
    road=road.resolve()
    env=dict(os.environ,SC=str(SC),SR=str(SR),CON8=str(CON),PART='fabric',
             PDK8=str(ROOT/'build/silicon/pdk'),T8=str(BUILD),STAGE='global')
    env.pop('MAKE_LIB',None)
    if road.is_relative_to(LOCAL):
        env['LD_LIBRARY_PATH']=str(LOCAL/'opt/or-tools/lib')+':'+str(LOCAL/'usr/lib/x86_64-linux-gnu')
    (DIR/'moves.txt').write_text(plan())
    for name,script,corner in [('move','relay','typ'),('route','route','typ')]+[
            (s+'_'+c,'pvt' if s=='global' else 'paths',c) for c in ('slow','typ','fast') for s in ('global','paths')]:
        with (DIR/(name+'.log')).open('w') as f:
            subprocess.run([road,'-threads','4' if script in ('route','relay') else '2','-no_init',
                '-no_splash','-exit',CON/('pipe_'+script+'.tcl')],env={**env,'CORNER':corner},cwd=DIR,
                stdout=f,stderr=subprocess.STDOUT,check=True)


def paths():
    names=['moves.txt','move.log','placed.def','route.log','global.def','fabric.guide','overflow.rpt']
    for c in PVT: names.extend(['global_'+c+'.log','paths_'+c+'.log'])
    return names


def sources():
    return {str(p.relative_to(ROOT)):digest(p) for p in
            [Path(__file__).resolve(),CON/'pipe_relay.tcl',OUT/'pipe_flow.json']}


def collect():
    require(plan()==(DIR/'moves.txt').read_text(),'buffer plan drift')
    cells,nets=read(BASE/'global.def')
    new,after=read(DIR/'global.def')
    require(new==cells and after==nets,'placed connectivity changed')
    def positions(path):
        return {k:(x,y,o) for k,x,y,o in re.findall(
            r'^    - (\S+) \S+ .*?\+ (?:PLACED|FIXED) \( (\d+) (\d+) \) (\w+)',path.read_text(),re.M)}
    a,b=(positions(folder/'global.def') for folder in [BASE,DIR])
    require(a.keys()==b.keys() and len(a)==len(cells),'incomplete placement')
    diff=[n for n in a if a[n]!=b[n]]
    require(all(cells[n.replace(chr(92),'')].startswith('sg13g2_') for n in diff),'macro movement')
    pvt={}
    for corner in PVT:
        f='global_'+corner+'.log'
        text=(DIR/f).read_text()
        def excluded(log): return log.split('BEGIN UNCONSTRAINED')[1].split('END UNCONSTRAINED')[0]
        require(excluded(text)==excluded((BASE/f).read_text()),'endpoint coverage changed')
        require(text.rstrip().endswith('SCREEN_DONE fabric global '+corner),'STA')
        slacks=re.findall(r'^ *(-?[\d.]+) +slack \(',text,re.M)
        require(len(slacks)==2,'STA coverage')
        groups={}
        t=(DIR/('paths_'+corner+'.log')).read_text()
        for name,kind,body in re.findall(r'^CHECK (\w+) (max|min)\n(.*?)^FINISHED',t,re.M|re.S):
            groups.setdefault(name,{})['setup' if kind=='max' else 'hold']=field(r'^ *(-?[\d.]+) +slack \(',body,float)
        pvt[corner]=dict(setup=float(slacks[0]),hold=float(slacks[1]),groups=groups,
            tns_ns=field(r'^tns ([-.\d]+)',text,float),
            start=field(r'^Startpoint: (\S+)',text,str),end=field(r'^Endpoint: (\S+)',text,str))
    return dict(sources=sources(),outputs={n:digest(DIR/n) for n in paths()},
         moved_buffers=field(r'^REPOSITION (\d+)',(DIR/'move.log').read_text()),
         changed_after_legalization=len(diff),checked_pins=len(nets),checked_cells=len(cells),
         mismatches=0,signoff=False,routing=routing((DIR/'route.log').read_text()),pvt=pvt)


def verify_relay(r):
    base=json.loads((OUT/'pipe_flow.json').read_text())['partitions']['fabric']
    require(r['sources']==sources() and set(r['outputs'])==set(paths()) and r['moved_buffers']==346
            and r['changed_after_legalization']>=r['moved_buffers'] and r['checked_pins']>=base['links']['pins_checked']
            and r['checked_cells']==base['links']['placed'] and r['mismatches']==0,'command placement')
    require(set(r['pvt'])==set(PVT) and r['routing']['macros']==28
            and r['routing']['routed_nets']==base['routing']['routed_nets'],'relay coverage')
    for c,d in r['pvt'].items():
        require((d['tns_ns']<0)==(d['setup']<0) and set(d['groups'])==set(base['path_groups'][c])
                and all(set(v)=={'setup','hold'} for v in d['groups'].values()),'relay checks')
    return True


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--openroad',type=Path,default=LOCAL/'usr/bin/openroad')
    p.add_argument('--reuse',action='store_true')
    opt=p.parse_args()
    if not opt.reuse: run(opt.openroad)
    r=collect()
    verify_relay(r)
    write(OUT/'pipe_relay.json',r)
    print(r['routing']['layers']['Total']['overflow'],r['pvt']['slow']['setup'],r['pvt']['slow']['hold'])
