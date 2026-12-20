"""Account for shared, isolated and enable nets on the routed top."""
from .silicon_links import read
from .silicon_capacity import require
import math

from ick.spine import WEST, EAST

MASK = {"west":WEST, "east":EAST}
WIDTH = 1280
NJ = 0.5 * 1.2**2 * 1e-6  # fF -> nJ per transition


def extract(folder, split):
    cells, pins = read(folder/'global.def')
    cap = {}
    for line in (folder/'caps.tsv').read_text().splitlines():
        name, pin, wire = line.split()
        require(name not in cap, 'duplicate capacitance')
        cap[name] = (float(pin)+float(wire))*1e15
    parent = {pins[k+'/X']:pins[k+'/A'] for k,v in cells.items()
              if v.startswith(('sg13g2_buf_', 'sg13g2_dlygate')) and k+'/X' in pins}
    used = set()
    def tree(sinks, sources):
        nets = set()
        roots = set()
        for pin in sinks:
            net = pins[pin]
            seen = set()
            while net in parent:
                require(net not in seen, 'cycle in buffer chain')
                seen.add(net)
                net = parent[net]
            roots.add(net)
            nets.update(seen | {net})
        require(len(roots)==1 and roots<=sources and used.isdisjoint(nets),
                'unexpected branch or shared segment '+str(roots))
        used.update(nets)
        return round(math.fsum(cap[n.replace(chr(92),'')] for n in nets),6)

    loads = {'common':[]}
    enables = {}
    if split:
        for name in MASK:
            loads[name] = []
            gates = [f'split[{b}].{name[0]}' for b in range(WIDTH)]
            require(all(cells[g].startswith('sg13g2_and2_') for g in gates),'missing isolation')
            enables[name] = tree([g+'/B' for g in gates], {name+'_on'})
    for b in range(WIDTH):
        sources = {f'bus[{b}]', f'activations.raw_data[{b}]' if b<1024
                   else f'activations.raw_scale[{b-1024}]'}
        sinks = [f'cluster[{i}].lane/source[{b}]' for i in range(8)]
        if split:
            loads['common'].append(tree([f'split[{b}].{s[0]}/A' for s in MASK], sources))
            for side,m in MASK.items():
                root = pins[f'split[{b}].{side[0]}/X']
                loads[side].append(tree([s for i,s in enumerate(sinks) if m>>i & 1], {root}))
        else:
            loads['common'].append(tree(sinks,sources))
    return dict(load_fF=loads,enable_fF=enables,segments=len(used),sinks=WIDTH*8)


def replay(bundle, flips, jobs, split):
    loads = bundle['load_fF']
    enables = bundle['enable_fF']
    require(set(loads)==({'common',*MASK} if split else {'common'}) and
            set(enables)==(set(MASK) if split else set()) and bundle['sinks']==10240 and
            bundle['segments']>=WIDTH*len(loads)+len(enables),'coverage')
    for vector in [*loads.values(),list(enables.values())]:
        require(all(math.isfinite(x) and x>0 for x in vector),'invalid capacitance')
    require(all(len(v)==WIDTH for v in loads.values()), 'incomplete bus')
    rows=[]
    for j in jobs:
        w,n,m = j['wave'],j['tokens'],j['mask']
        edges = flips[f'{w}.{n}']
        require(len(edges)==WIDTH and sum(edges)==j['source_toggles'] and
                all(0<=x<=4095 for x in edges) and 0<m<256,'bad transition vector')
        def cost(vec):
            return math.fsum(a*b for a,b in zip(edges,vec,strict=True))*NJ
        profile = {side:round(cost(v),6) for side,v in loads.items()}
        parts = {side:value if side=='common' or m&MASK[side] else 0.0
                 for side,value in profile.items()}
        # Sensitivity: charge every segment twice more, including both enable
        # trees. This is a scenario, not a bound on glitches/internal power.
        boundary = 2*NJ*(sum(map(sum,loads.values()))+sum(enables.values()))
        rows.append(dict(job=j['job'],tokens=n,mask=m,parts_nJ=parts,profile_nJ=profile,
                         nJ=round(sum(parts.values()),6),two_edges_nJ=round(boundary,6)))
    return rows
