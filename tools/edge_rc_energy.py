"""Reprice v0.7 activation transfers with routed 16-bit SPEF and signed adjacent transitions."""
from argparse import ArgumentParser
from collections import Counter,defaultdict
from functools import lru_cache
import json
from math import isclose, isfinite
from pathlib import Path
import re
import numpy as np

from . import isolation_energy as iso
from .shared_common import ROOT, OUT, digest, write

SPEF = ROOT/'build/physical07/long_rcx.spef'
MASKS = (15,240,3,17,255)
LAYERS = ('a','b0','b1','b2','b3','b4','b5','b6')
CONVERSION = iso.CV*1e-6
REPORTS = ('isolation_energy','physical07_road','edge_wide','shared_map')


def require(value,message):
    if not value:
        raise ValueError(message)


def check(actual,expected,eps=1e-7):
    require(isclose(actual,expected,rel_tol=1e-10,abs_tol=eps),
            f'RC energy mismatch {actual} vs {expected}')


def parse_spef(text):
    """Resolve internal nodes and pair mirrored coupling entries before charging any energy."""
    for header in ('*C_UNIT 1 PF','*R_UNIT 1 OHM','"PIN_CAP NONE"'):
        require(header in text,'unknown SPEF units or pin treatment')
    names = dict(re.findall(r'(?m)^(\*\d+)\s+(\S+)$',text.split('*PORTS')[0]))
    owner,nets = {},{}
    pairs = defaultdict(list)
    for block in text.split('*D_NET ')[1:]:
        net_id,total = block.splitlines()[0].split()
        name = names[net_id]
        require(name not in nets,'duplicate net')
        ports,rc = block.split('*CONN')[1].split('*CAP')
        caps,res = rc.split('*RES')
        ground = {}
        for line in caps.strip().splitlines():
            _,*key,value = line.split()
            ff = float(value)*1000
            require(isfinite(ff) and ff>=0,'bad capacitance')
            if len(key)==2:
                pairs[tuple(sorted(key))].append((name,ff))
            else:
                node, = key
                require(node not in owner,'duplicate nodal capacitance')
                owner[node] = name
                ground[node] = ff
        nodes = dict(ground)
        edges = defaultdict(list)
        for line in res.split('*END')[0].strip().splitlines():
            _,i,j,r = line.split()
            r = float(r)
            require(i in ground and j in ground and isfinite(r) and r>=0,'bad SPEF resistor')
            edges[i].append((j,r))
            edges[j].append((i,r))
        pins = {}
        for line in ports.strip().splitlines():
            kind,node,direction,*_ = line.split()
            if kind=='*P':
                if direction=='I':
                    pins['src'] = node
            elif direction=='O':
                pins['src'] = node
            else:
                cell = names[node.split(':')[0]]
                pins[cell.removeprefix('u_')] = node
        nets[name] = dict(total=float(total)*1000,ground=sum(ground.values()),nodes=nodes,
                          edges=edges,pins=pins)
    unique = Counter()
    for (i,j),rows in pairs.items():
        a,b = owner[i],owner[j]
        require(a!=b and len(rows)==2 and {x[0] for x in rows}=={a,b},
                'unpaired or duplicate coupling')
        cap = rows[0][1]
        check(cap,rows[1][1],1e-10)
        for net,node in ((a,i),(b,j)):
            nets[net]['nodes'][node] += cap
        unique[tuple(sorted((a,b)))] += cap
    for net in nets.values():
        check(sum(net['nodes'].values()),net['total'],.00025)
    return nets,unique,len(pairs)


def elmore(net,loads):
    """One incident capacitance per node for static library lookup and slew propagation."""
    caps = net['nodes'].copy()
    pins = net['pins']
    require(set(pins)==set(loads)|{'src'},'unexpected routed endpoints')
    for name,c in loads.items():
        caps[pins[name]] += c
    root = pins['src']
    order = [root]
    parent = {root:(None,0)}
    for node in order:
        for nxt,res in net['edges'][node]:
            if nxt==parent[node][0]:
                continue
            require(nxt not in parent,'cyclic RC net')
            order.append(nxt)
            parent[nxt] = (node,res)
    require(len(order)==len(caps),'disconnected RC net')
    for node in reversed(order[1:]):
        caps[parent[node][0]] += caps[node]
    tau = {root:0.}
    for node in order[1:]:
        prev,r = parent[node]
        tau[node] = tau[prev]+r*caps[node]*1e-6
    return caps[root],{name:tau[pins[name]] for name in loads}


def data_key(net):
    m = re.fullmatch(r'(a|b[0-6])_(\d+)',net)
    return (m[1],int(m[2])) if m else None


def geometry(nets,pairs,count,tree):
    data = {f'{layer}_{k}' for layer in LAYERS for k in range(16)}
    require({n for n in nets if data_key(n)}==data,'incomplete slice')
    per = {}
    for layer in LAYERS:
        seg = [nets[f'{layer}_{k}'] for k in range(16)]
        per[layer] = dict(ground_fF=sum(x['ground'] for x in seg)/16,
                          incident_fF=sum(sum(x['nodes'].values()) for x in seg)/16)
    d2d = sum(v for (a,b),v in pairs.items() if a in data and b in data)/16
    d2other = sum(v for (a,b),v in pairs.items() if (a in data)!=(b in data))/16
    g = sum(x['ground_fF'] for x in per.values())
    c = sum(x['incident_fF'] for x in per.values())
    check(c,g+2*d2d+d2other)
    return dict(segments=per,ground_fF=g,incident_fF=c,data_pair_fF=d2d,
                data_other_fF=d2other,unique_node_pairs=count,
                prior_fF=sum(e['c_ff'] for rows in tree.values() for e in rows),
                d_net_fF=sum(nets[n]['total'] for n in sorted(data))/16)


def trace(a,t,wave,jobs):
    # One 256-beat row repeated 16 times. Scales hold during non-group heads.
    a,t = [np.roll(x,-8*wave,axis=0) for x in (a,t)]
    code = a[:8].reshape(8,32,8,16).transpose(1,2,0,3).reshape(256,128).view('u1')
    scales = t[:8].T.copy().view('u1').reshape(32,32).repeat(8,axis=0)
    bits = np.unpackbits(np.hstack((code,scales)),axis=1,bitorder='little').astype('i1')
    change = bits-np.roll(bits,1,axis=0)
    live = np.stack([(change==d).sum(axis=0)*16 for d in (1,-1)])
    events = iso.vectors(a,t,8)
    require(np.array_equal(events[:2],live-np.stack([change[0]==d for d in (1,-1)])),
            'nonmatching serial packing')
    toggles = int(events[:2].sum())
    ids = {}
    for job in jobs:
        mask = job['mask']
        if (job['wave'],job['tokens'],job['cycles'])!=(wave,8,4123) or mask not in MASKS:
            continue
        require([job[k] for k in ('source_toggles','low_toggles','high_toggles')]==
                [toggles,toggles*bool(mask&15),toggles*bool(mask&240)],'RTL activity differs')
        ids[f'{mask:02x}'] = job['job']
    require(set(ids)==({'ff'} if wave==0 else {f'{m:02x}' for m in MASKS}),'missing simulation run')
    return events,live,change,dict(wave=wave,jobs=ids,rtl_toggles=toggles,
                                  cyclic_toggles=int(live.sum()),wrap=int(abs(change[0]).sum()))


def pair_counts(change):
    """Signed transitions for each routed lane, summed over 80 tiles and 16 replays."""
    s = change.reshape(-1,16).astype('int64')
    active = abs(s)
    coincident = (active.T@active)*16
    signed = (s.T@s)*16
    return np.diag(coincident),(coincident+signed)//2,(coincident-signed)//2


def wire_energy(nets,pairs,counts,mask):
    total,same,opposite = counts
    def lane(name):
        key = data_key(name)
        if key is not None:
            layer,k = key
            if layer=='a' or iso.wings(mask)[int(layer[1])>=3]:
                return k
        return None
    ground = incident = single = parallel = reverse = 0.
    for net,d in nets.items():
        i = lane(net)
        if i is not None:
            ground += d['ground']*total[i]
            incident += sum(d['nodes'].values())*total[i]
    for (a,b),c in pairs.items():
        i,j = lane(a),lane(b)
        # One physical pair only. A held side or a control has zero signed data change.
        if i is None or j is None:
            if i is not None or j is not None:
                single += c*total[i if i is not None else j]
        else:
            single += c*(total[i]+total[j]-2*(same[i,j]+opposite[i,j]))
            parallel += c*same[i,j]
            reverse += c*opposite[i,j]
    check(incident,ground+single+2*(parallel+reverse),.0001)
    return dict(ground_nJ=ground*CONVERSION,single_nJ=single*CONVERSION,
                same_separated_nJ=2*parallel*CONVERSION,opposite_separated_nJ=2*reverse*CONVERSION,
                separate_nJ=incident*CONVERSION,aligned_nJ=(ground+single+4*reverse)*CONVERSION)


def internal_model(nets,tree,b,cin,gate,pins,launch):
    """Static 1× incident C for driver interpolation. Substitute real pin C for probe BUFs."""
    max_load = Counter()
    @lru_cache(None)
    def price(k,kind,leaf,role,edge):
        cost = np.zeros((3,2))  # trunk, low, high. Pin and cell-internal energy.
        def walk(node,slew):
            root = node=='root'
            name = f'{"a" if root else node}_{k}'
            loads = {}
            for e in tree[node]:
                dst = e['dst']
                loads[f'{dst}_{k}'] = (cin[role] if root else
                                       leaf if dst.startswith('q') else b.cin_fF)
            load,tau = elmore(nets[name],loads)
            max_load[node] = max(max_load[node],load)
            if root:
                _,out = launch('wide',kind,load,edge)
                pos = 0
            else:
                pos = 1 if node in ('b0','b1','b2') else 2
                arc = gate['isolated'] if node in iso.SIDES and role=='isolated' else b.lookup
                _,out,internal = arc(slew,load,edge)
                cost[pos,1] += internal
            cost[pos,0] += sum(loads.values())*iso.CV
            for e in tree[node]:
                dst = e['dst']
                if not dst.startswith('q'):
                    walk(dst,iso._advance(out,tau[f'{dst}_{k}']))
        walk('root',None)
        return cost
    tables = {role:np.array([[price(i%16,'code' if i<1024 else 'scale',leaf,role,e)
                              for i,leaf in enumerate(pins)] for e in iso.EDGES])
              for role in ('direct','isolated')}
    return tables,dict(max_load)


def _refs():
    src = [ROOT/'tools/edge_rc_energy.py']+[OUT/f'{n}.json' for n in (*REPORTS,'physical07')]
    return {str(f.relative_to(ROOT)):digest(f) for f in src}


def _read(name):
    return json.loads((OUT/f'{name}.json').read_text())


def _cost(mask,wire,terms,fixed,old):
    live = [True,*iso.wings(mask)]
    pin,cell = terms[live].sum(axis=0)
    common = fixed+pin+cell
    return dict(wire=wire,pin_nJ=pin,internal_nJ=cell,fixed_nJ=fixed,prior_nJ=old,
                separate_nJ=common+wire['separate_nJ'],aligned_nJ=common+wire['aligned_nJ'])


def analyze(lib,memdir,real):
    prior,road,sim,mapping = map(_read,REPORTS)
    iso.verify_isolation(prior)
    require(digest(SPEF)==road['long']['spef_sha256'] and digest(real)==prior['fixture_sha256'],
            'stale SPEF or fixture')
    target, = [m for m in mapping['cases'] if m['n']==8 and not m['relay']]
    require(digest(iso.BUILD/'group8_r0/mapped.json')==target['mapped_sha256'],'stale netlist')
    nets,pairs,count = parse_spef(SPEF.read_text())
    tree = iso.topology(8,'shared',spacing_um=528,buffer='BUF_X4')
    geo = geometry(nets,pairs,count,tree)
    geo['slice_pin_geometry_fF'] = _read('physical07')['physical']['data_wire_fF_per_bit']
    pins = iso.loads(lib)
    src = iso._checked(lib,iso.LIB_SHA)
    launch,_ = iso._sources(src,memdir)
    b = iso.load_buffers(lib)['BUF_X4']
    cell = iso._section(src,'cell','AND2_X4')
    gate = {k:iso._arc(iso._section(cell,'pin','ZN'),p)
            for k,p in (('isolated','A1'),('enable','A2'))}
    cin = dict(direct=b.cin_fF,isolated=iso._cin(cell,'A1'))
    nominal, = [r for r in prior['rc'] if r['factor']==1 and r['layout']=='wide']
    ctrl = nominal['enable']
    old = iso._tree_model(tree,b,gate,ctrl,cin,pins,1,launch,'wide')
    tables,max_load = internal_model(nets,tree,b,cin,gate,pins,launch)
    traces = []
    with np.load(real,allow_pickle=False) as fixture:
        for wave in (0,3):
            events,live,change,row = trace(fixture['a'][0],fixture['t'][0],wave,sim['jobs'])
            baseline = iso._case(events,8,0,old,ctrl,prior['area'],pins,1)
            counts = pair_counts(change)
            prices = {k:np.einsum('ek,ekst->st',live,v)*1e-6 for k,v in tables.items()}
            direct = _cost(255,wire_energy(nets,pairs,counts,255),prices['direct'],
                           baseline['direct_leak_nJ'],baseline['direct_nJ'])
            masks = {}
            for mask in MASKS:
                tag = f'{mask:02x}'
                ref = baseline['masks'][tag+'>'+tag]
                m = _cost(mask,wire_energy(nets,pairs,counts,mask),prices['isolated'],
                          baseline['direct_leak_nJ']+baseline['extra_fixed_nJ'],ref['isolated_nJ'])
                k = mask.bit_count()
                for scenario in ('prior','aligned','separate'):
                    v = m[scenario+'_nJ']
                    m[scenario+'_saving_nJ'] = direct[scenario+'_nJ']-v
                    m[scenario+'_threshold_pJ'] = (v-k*baseline['private_each_nJ'])*1000/((k-1)*4096)
                masks[tag] = m
            traces.append(dict(**row,direct=direct,masks=masks,private_each_nJ=baseline['private_each_nJ']))
    return dict(source_sha256=_refs(),spef_sha256=digest(SPEF),lib_sha256=iso.LIB_SHA,
                fixture_sha256=digest(real),geometry=geo,peak_load_fF=max_load,
                layout='wide',layer=0,tokens=8,cycles=4379,slice_bits=16,repetitions=80,
                traces=traces,signoff=False,whole_chip=False)


def verify_rc_energy(report):
    """Check saved evidence and accounting without model, Liberty, RCX or SPEF."""
    prior,road,sim = map(_read,REPORTS[:3])
    iso.verify_isolation(prior)
    require(report['source_sha256']==_refs() and report['lib_sha256']==iso.LIB_SHA and
            report['spef_sha256']==road['long']['spef_sha256'] and
            report['fixture_sha256']==prior['fixture_sha256'] and report['layer']==0 and
            report['layout']=='wide' and report['tokens']==8 and report['cycles']==4379 and
            report['slice_bits']==16 and report['repetitions']==80 and not report['signoff'] and
            not report['whole_chip'],'stale or invalid RC energy evidence')
    geo = report['geometry']
    extracted = road['long']['extracted']
    check(geo['unique_node_pairs']*2,extracted['coupling_entries'])
    check(geo['unique_node_pairs'],extracted['coupling_pairs'])
    check(geo['ground_fF'],extracted['data_ground_fF_per_bit'],1e-6)
    check(geo['incident_fF']-geo['ground_fF'],extracted['data_coupled_fF_per_bit'],1e-6)
    check(geo['slice_pin_geometry_fF'],_read('physical07')['physical']['data_wire_fF_per_bit'])
    tree = iso.topology(8,'shared',spacing_um=528,buffer='BUF_X4')
    check(geo['prior_fF'],sum(e['c_ff'] for rows in tree.values() for e in rows))
    check(geo['d_net_fF'],road['long']['data_wire_fF_per_bit'],1e-6)
    check(geo['incident_fF'],geo['d_net_fF'],.002)
    check(geo['incident_fF'],geo['ground_fF']+2*geo['data_pair_fF']+geo['data_other_fF'])
    for k in ('ground_fF','incident_fF'):
        check(geo[k],sum(v[k] for v in geo['segments'].values()))
    require(report['peak_load_fF']['root']<prior['drivers']['mux_new_max_fF'],'MUX overloaded')
    source, = [r for r in prior['rc'] if r['layout']=='wide' and r['factor']==1]
    base, = [r for r in source['cases'] if r['layer']==0 and r['tokens']==8]
    for wave,row in zip((0,3),report['traces'],strict=True):
        expected = {f'{x:02x}' for x in MASKS}
        require(row['wave']==wave and set(row['masks'])==expected and
                set(row['jobs'])==({'ff'} if wave==0 else expected),'missing simulated masks')
        check(row['cyclic_toggles'],row['rtl_toggles']+row['wrap'])
        for tag,j in row['jobs'].items():
            job = sim['jobs'][j]
            require(job['mask']==int(tag,16) and job['wave']==wave and
                    job['source_toggles']==row['rtl_toggles'],'simulation mismatch')
        direct = row['direct']
        if wave==0:
            check(base['direct_nJ'],direct['prior_nJ'])
        for m in [direct,*row['masks'].values()]:
            w = m['wire']
            common = m['pin_nJ']+m['internal_nJ']+m['fixed_nJ']
            check(w['aligned_nJ'],w['ground_nJ']+w['single_nJ']+2*w['opposite_separated_nJ'])
            check(w['separate_nJ'],w['ground_nJ']+w['single_nJ']+
                  w['same_separated_nJ']+w['opposite_separated_nJ'])
            for mode in ('aligned_nJ','separate_nJ'):
                check(m[mode],common+w[mode])
        for tag,m in row['masks'].items():
            if wave==0:
                check(m['prior_nJ'],base['masks'][tag+'>'+tag]['isolated_nJ'])
            k = int(tag,16).bit_count()
            for mode in ('prior','aligned','separate'):
                check(m[mode+'_saving_nJ'],direct[mode+'_nJ']-m[mode+'_nJ'])
                check(m[mode+'_threshold_pJ']*(k-1)*4.096,m[mode+'_nJ']-k*row['private_each_nJ'])
        for a,b in [('ff','11'),('0f','03')]:
            check(row['masks'][a]['aligned_nJ'],row['masks'][b]['aligned_nJ'])
    return True


if __name__=='__main__':
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--lib',type=Path,default=iso.LIB)
    parser.add_argument('--memdir',type=Path,default=iso.MEMDIR)
    parser.add_argument('--real',type=Path,default=iso.FIXTURE)
    parser.add_argument('--verify',action='store_true')
    args = parser.parse_args()
    data = _read('edge_rc_energy') if args.verify else analyze(args.lib,args.memdir,args.real)
    verify_rc_energy(data)
    if not args.verify:
        write(OUT/'edge_rc_energy.json',data)
    print('Verified RCX energy against 2 activation waves and 5 steady masks.')
