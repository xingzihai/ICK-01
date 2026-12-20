"""Absolute routed A input wire energy and buffer costs for the nine-macro block."""
from argparse import ArgumentParser
from collections import Counter, defaultdict
from functools import lru_cache
from pathlib import Path
import re
import numpy as np

from . import edge_padding_energy as pre
from .edge_rc_energy import elmore
from .isolation_energy import _advance
from .shared_common import ROOT, OUT, digest, write

DIR = ROOT/'build/edge'
ARTIFACTS = ('routed.def','detailed.v','store.spef')
BUS = [(p,i) for p,n in pre.WIDTHS.items() for i in range(n)]
DEPTH = 16
require,same = pre._require,pre._same


def _refs():
    return {str(p.relative_to(ROOT)):digest(p) for p in (Path(__file__).resolve(),
            ROOT/'tools/edge_rc_energy.py',OUT/'edge_padding_energy.json')}


def _cells(deftext,verilog,depths):
    """Trace each chain from the port through any extra CTS hold fix to the old loads."""
    tag = r'(?:delay_a_(?:data|scale)_\d+_\d+|hold\d+)'
    placed = dict(re.findall(r'(?m)^    - ('+tag+r') (\w+) (?:\+ SOURCE TIMING )?\+ PLACED ',deftext))
    rows = re.findall(r' (\w+) ('+tag+r') \(\.A\((\S+)\),\s*\.Z\((\S+)\)\);',verilog)
    by_input = {a:(name,cell,z) for cell,name,a,z in rows}
    require(len(rows)==len(placed)==len(by_input),'missing placed stages or branched chain')
    cells,chains = {},{}
    for p,i in BUS:
        port = f'{p}[{i}]'
        pin = port
        chain = []
        kth = 0
        while pin in by_input:
            name,cell,z = by_input[pin]
            require(placed[name]==cell and name not in cells,'missing cell or loop')
            if name.startswith('hold'):
                require(z=='net'+name[4:],'wrong repair net')
            else:
                require(name==f'delay_{p}_{i}_{kth}' and z==name+'_net','broken chain')
                kth += 1
            cells[name] = cell
            chain.append((name,z))
            pin = z
        require(chain and kth==depths[p],'chain depth')
        chains[p,i] = chain
    require(len(cells)==len(placed),'unused stages')
    return cells,chains


def _library(lib,memdir,counts):
    src = pre._checked(lib,pre.LIB_SHA)
    macro = pre._macro(memdir,'scale')
    @lru_cache(None)
    def pin(cell,key):
        if cell==macro['name']:
            return macro['input_fF'][key.split('[')[0]]
        return pre._value(pre._section(pre._section(src,'cell',cell),'pin',key),'capacitance')
    lut = {}
    for cell in counts:
        obj = pre._section(src,'cell',cell)
        out = pre._section(obj,'pin','Z')
        require(re.search(r'function\s*:\s*"A"',out),'nonpositive stage')
        states = {re.search(r'when\s*:\s*"([^"]+)"',s)[1]:pre._value(s,'value')
                  for s in re.split(r'\bleakage_power\s*\(\s*\)\s*{',obj)[1:]}
        lut[cell] = dict(arc=pre._arc(out,'A'),cin=pin(cell,'A'),area=pre._value(obj,'area'),
                         leak=[states['!A'],states['A']])
    return pin,lut


def _network(text,cells,pin,chains=None):
    """Extract each stage and its input port. Treat each incident coupling once on the switching endpoint."""
    require(all(x in text for x in ('"PIN_CAP NONE"','*C_UNIT 1 PF','*R_UNIT 1 OHM')),
            'invalid SPEF assumptions')
    names = dict(re.findall(r'(?m)^(\*\d+) (\S+)$',text.split('*PORTS')[0]))
    if chains is None:
        chains = {(p,i):[(f'delay_{p}_{i}_{k}',f'delay_{p}_{i}_{k}_net') for k in range(DEPTH)] for p,i in BUS}
    indices = {f'{p}[{i}]':(p,i,-1) for p,i in BUS}
    for (p,i),chain in chains.items():
        for k,(_,net) in enumerate(chain):
            require(net not in indices,'multiple drivers')
            indices[net] = p,i,k
    routes = {}
    for block in text.split('*D_NET ')[1:]:
        key,ff = block.partition('\n')[0].split()
        name = names[key]
        if name not in indices:
            continue
        row = indices[name]
        p,i,k = row
        chain = chains[p,i]
        require(row not in routes,'duplicate stage')
        conn,part = block.split('*CONN')[1].split('*CAP')
        caps,res = part.split('*RES')
        pins,loads = {},{}
        for ln in conn.strip().splitlines():
            kind,node,direction,*rest = ln.split()
            if kind=='*P':
                require(k==-1 and node==name and direction=='I','unexpected input port')
                pins['src'] = node
                continue
            ref,terminal = node.split(':')
            inst = names[ref]
            kind = rest[-1]
            if direction=='O':
                require(k>=0 and (inst,name)==chain[k] and terminal=='Z' and cells[inst]==kind,
                        'wrong net driver')
                pins['src'] = node
            else:
                if k<len(chain)-1:
                    require(inst==chain[k+1][0] and terminal=='A' and kind==cells[inst],
                            'unexpected chain fanout')
                pins[node] = node
                loads[node] = pin(kind,terminal)
        require('src' in pins and loads and (k==len(chain)-1 or len(loads)==1),'missing chain connection')
        ground,coupling = {},[]
        for ln in caps.strip().splitlines():
            _,*nodes,v = ln.split()
            cap = float(v)*1000
            require(cap>=0,'negative capacitance')
            if len(nodes)==1:
                ground[nodes[0]] = cap
            else:
                coupling.append((nodes,cap))
        both = ground.copy()
        for (a,b),v in coupling:
            require((a in ground)!=(b in ground),'coupling must touch one local node')
            both[a if a in ground else b] += v
        require(abs(sum(both.values())-float(ff)*1000)<.001,'SPEF capacitance mismatch')
        edges = defaultdict(list)
        for ln in res.split('*END')[0].strip().splitlines():
            _,a,b,r = ln.split()
            edges[a].append((b,float(r)))
            edges[b].append((a,float(r)))
        def rc(nodes):
            load,tau = elmore(dict(nodes=nodes,edges=edges,pins=pins),loads)
            return sum(nodes.values()),load,max(tau.values())
        routes[row] = rc(ground),rc(both)
    require(len(routes)==len(indices),'incomplete route')
    return routes


def _prices(cells,routes,lut,mode,chains):
    # Model the source-to-first input separately. Do not count existing terminal input-pin CV².
    initial = pre._input_slew()
    wires = np.zeros((len(BUS),max(map(len,chains.values()))+1))
    price = np.zeros((2,len(BUS),2))
    leak = np.zeros((len(BUS),2))
    for bit,(p,i) in enumerate(BUS):
        path = [routes[p,i,k][mode] for k in range(-1,len(chains[p,i]))]
        # Align the final segment across chains of different depths.
        wires[bit,:len(path)-1] = [r[0] for r in path[:-1]]
        wires[bit,-1] = path[-1][0]
        for d,edge in enumerate(('rise','fall')):
            slew = _advance(initial,path[0][2])
            for k,(_,load,tau) in enumerate(path[1:]):
                c = lut[cells[chains[p,i][k][0]]]
                _,out,v = c['arc'](slew,load,edge)
                price[d,bit,0] += v
                price[d,bit,1] += c['cin']*pre.CV
                slew = _advance(out,tau)
                if not d:
                    leak[bit] += c['leak']
    return wires,price,leak


def _trial(cells,routes,lut,mode,held,prior,chains):
    wires,price,leak = _prices(cells,routes,lut,mode,chains)
    profiles = {}
    for policy in pre.POLICIES:
        bits = held.astype(float)
        if policy!='hold_scale':
            bits[np.arange(len(bits))%8!=0,1024:] = 0 if policy=='packet_zero' else .5
        previous = np.zeros(len(BUS))
        rows = []
        for i,wave in enumerate(bits.reshape(4,256,1280)):
            edges = pre.transitions(wave,previous)
            previous = wave[-1]
            ref = prior['profiles'][policy][i]
            same(edges.sum(),sum(p['rise']+p['fall'] for p in ref['ports']))
            internal,pins = np.einsum('dk,dkj->j',edges,price)*1e-6
            wire = edges.sum(axis=0)@wires*pre.CV*1e-6
            one = wave.sum(axis=0)
            fill = ((256-one)@leak[:,0]+one@leak[:,1])*pre.PERIOD_NS*1e-9
            idle = ((1-previous)@leak[:,0]+previous@leak[:,1])*pre.PERIOD_NS*1e-9
            rows.append(dict(wave=i,internal_nJ=internal,input_pins_nJ=pins,
                             port_wire_nJ=wire[0],interstage_wire_nJ=wire[1:-1].sum(),
                             final_wire_nJ=wire[-1],output_wires_nJ=wire[1:].sum(),
                             dynamic_nJ=internal+pins+wire.sum(),fill_leak_nJ=fill,
                             held_per_cycle_nJ=idle,quiet_execution_leak_nJ=idle*pre.EXEC))
        profiles[policy] = rows
    return dict(incident_coupling_multiplier=mode,per_stage_wires_fF=wires.sum(axis=0).tolist(),
                output_wires_fF=wires[:,1:].sum(),port_wire_fF=wires[:,0].sum(),
                random_idle_dynamic_per_cycle_nJ=(.25*price.sum()+.5*pre.CV*wires.sum())*1e-6,
                profiles=profiles)


def analyze(lib,memdir,real,variant='padded'):
    directory = DIR/variant
    physical = pre._read('edge_'+variant+'_detailed')
    depths = physical['padding']['depths']
    refs = _refs()
    source = {k:digest(directory/k) for k in ARTIFACTS}
    padding = pre._read('edge_padding_energy')
    pre.verify_padding_energy(padding)
    cells,chains = _cells((directory/'routed.def').read_text(),(directory/'detailed.v').read_text(),depths)
    counts = Counter(cells.values())
    pin,lut = _library(lib,memdir,counts)
    routes = _network((directory/'store.spef').read_text(),cells,pin,chains)
    held,h = pre._load_inputs(real)
    trials = [_trial(cells,routes,lut,k,held,padding['scenarios'][0],chains) for k in (0,1)]
    require(refs==_refs() and source=={k:digest(directory/k) for k in ARTIFACTS},'changed input')
    return dict(variant=variant,depth_histogram=Counter(str(len(chain)) for chain in chains.values()),source_sha256=refs,physical_sha256=source,fixture_sha256=h,
                lib_sha256=pre.LIB_SHA,cell_counts=counts,nets=len(routes),
                area_um2=sum(n*lut[c]['area'] for c,n in counts.items()),
                mean_leak_uW=sum(n*sum(lut[c]['leak'])*.0005 for c,n in counts.items()),
                cases=trials,absolute_path_budget=True,includes_original_sink_pins=False,signoff=False)


def verify_pad_rc(report):
    """Read only checked-in evidence, no generated physical files."""
    reference = pre._read('edge_padding_energy')
    pre.verify_padding_energy(reference)
    variant = report['variant']
    require(variant in ('padded','trim'),'unknown variant')
    annotated = pre._read('edge_'+variant+'_annotation')['files']
    files = report['physical_sha256']
    require(set(files)==set(ARTIFACTS) and
            all(files[k]==annotated[k] for k in ('routed.def','store.spef')),
            'different routed block')
    detailed = pre._read('edge_'+variant+'_detailed')
    require(all(files[k]==detailed['outputs'][k] for k in ARTIFACTS),'different readback')
    h = report['depth_histogram']
    total = sum(int(k)*v for k,v in h.items())
    require(sum(h.values())==len(BUS) and total==detailed['hold_buffers']+
            sum(pre.WIDTHS[p]*detailed['padding']['depths'][p] for p in pre.WIDTHS),'repair counts')
    require(report['source_sha256']==_refs() and report['lib_sha256']==pre.LIB_SHA and
            report['fixture_sha256']==reference['fixture_sha256'] and
            report['absolute_path_budget'] and not report['signoff'] and
            not report['includes_original_sink_pins'],'changed accounting inputs')
    require(sum(report['cell_counts'].values())==total and
            report['nets']==total+len(BUS) and
            report['mean_leak_uW']>0 and report['area_um2']>0,'bad chain sizes')
    lo,hi = report['cases']
    for mode,trial in enumerate((lo,hi)):
        w = trial['per_stage_wires_fF']
        require(trial['incident_coupling_multiplier']==mode and len(w)==max(map(int,h))+1 and
                min(w)>0 and trial['random_idle_dynamic_per_cycle_nJ']>0,'bad wire budget')
        same(w[0],trial['port_wire_fF'])
        same(sum(w[1:]),trial['output_wires_fF'])
        require(set(trial['profiles'])==set(pre.POLICIES),'missing activity')
        for name,rows in trial['profiles'].items():
            for i,row in zip(range(4),rows,strict=True):
                require(row['wave']==i and min(row.values())>=0,'bad activity case')
                same(row['output_wires_nJ'],row['interstage_wire_nJ']+row['final_wire_nJ'])
                same(row['dynamic_nJ'],row['internal_nJ']+row['input_pins_nJ']+
                     row['output_wires_nJ']+row['port_wire_nJ'])
                same(row['held_per_cycle_nJ']*pre.EXEC,row['quiet_execution_leak_nJ'])
                base = lo['profiles'][name][i]
                for key in ('input_pins_nJ','held_per_cycle_nJ','fill_leak_nJ'):
                    same(row[key],base[key])
                require(row['output_wires_nJ']>=base['output_wires_nJ'] and
                        row['port_wire_nJ']>=base['port_wire_nJ'],'bad coupling charge')
    require(all(a<=b for a,b in zip(lo['per_stage_wires_fF'],hi['per_stage_wires_fF'],strict=True)),
            'negative coupling')
    return True


if __name__=='__main__':
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--lib',type=Path,default=pre.LIB)
    parser.add_argument('--memdir',type=Path,default=pre.MEMDIR)
    parser.add_argument('--real',type=Path,default=pre.FIXTURE)
    parser.add_argument('--verify',action='store_true')
    args = parser.parse_args()
    for variant,key in [('padded','edge_pad_rc'),('trim','edge_trim_rc')]:
        result = pre._read(key) if args.verify else analyze(args.lib,args.memdir,args.real,variant)
        require(result['variant']==variant,'wrong variant')
        verify_pad_rc(result)
        if not args.verify:
            write(OUT/(key+'.json'),result)
        print(variant,result['depth_histogram'],result['nets'],'extracted nets')
