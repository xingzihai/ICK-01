"""Read back OpenROAD DEF and reconstruct contacts without relying on route labels.

Supports the rectangular Nangate45 cells and the DEF grammar used by the two
physical07 runs. Unrecognized shapes or net segments stop the audit.
"""
from collections import Counter, defaultdict
import re
from .physical07 import ROW, PITCH, gap


def section(text,name):
    body=re.search(r'(?ms)^'+name+r' (\d+) ;(.*?)^END '+name+'$',text)
    if body is None: raise ValueError('missing DEF section '+name)
    entries=re.findall(r'(?ms)^\s*- (\w+) (.*?)\s*;',body[2])
    if len(entries)!=int(body[1]) or len(dict(entries))!=len(entries):
        raise ValueError('DEF entries '+name)
    return dict(entries)


def generated_via(body):
    # pdngen emits array rules. Coordinates use the DEF center, in DBU.
    match=re.fullmatch(r'\+ VIARULE \S+ \+ CUTSIZE (\d+) (\d+) +\+ LAYERS metal(\d+) via\3 metal(\d+)'
                       r' +\+ CUTSPACING (\d+) (\d+) +\+ ENCLOSURE (\d+) (\d+) (\d+) (\d+)'
                       r'(?: +\+ ROWCOL (\d+) (\d+))?',body)
    if not match: raise ValueError('unknown via definition '+body)
    w,h,lo,hi,sx,sy,ax,ay,bx,by,n,m=map(int,match.groups('1'))
    if hi!=lo+1: raise ValueError('nonadjacent via')
    x=(m*w+(m-1)*sx)//2
    y=(n*h+(n-1)*sy)//2
    return {lo:(-x-ax,-y-ay,x+ax,y+ay),hi:(-x-bx,-y-by,x+bx,y+by)}


def audit_def(d,src):
    """Compare expected pins and reconstruct signal and rail connectivity by shape."""
    if not re.search(r'(?m)^UNITS DISTANCE MICRONS 2000 ;$',src):
        raise ValueError('unexpected DEF units')
    cells=section(src,'COMPONENTS')
    ports=section(src,'PINS')
    nets=section(src,'NETS')
    power=section(src,'SPECIALNETS')
    if (cells.keys()!=d.cells.keys() or ports.keys()!=d.ports.keys() or
        nets.keys()!=d.netpins.keys() or set(power)!=set(('VDD','VSS'))):
        raise ValueError('net, cell or pin inventory changed')
    # Each coordinate is in DEF units. A union operation is allowed only by
    # physical contact or a via, never merely because two net labels agree.
    parent=[]
    shapes=defaultdict(list)
    tags=[]
    obstruct=set()
    def root(i):
        while i!=parent[i]:
            parent[i]=parent[parent[i]]
            i=parent[i]
        return i
    def add(l,rect,net,tag):
        a,b,c,e=rect
        if a>=c or b>=e: raise ValueError(('invalid rectangle',rect))
        idx=len(parent)
        parent.append(idx)
        shapes[l].append((a,b,c,e,net,tag,idx))
        tags.append(net)
        return idx
    terminals=0
    occupied=defaultdict(list)
    for cell,info in cells.items():
        match=re.fullmatch(r'(\w+) \+ (?:PLACED|FIXED) \( (\d+) (\d+) \) (N|S|FS|FN)',info)
        if not match or match[1]!=d.cells[cell][0]: raise ValueError(('cell mismatch',cell,info))
        kind,sx,sy,orient=match.groups()
        x,y=int(sx),int(sy)
        width,pieces=d.macros[kind]
        if x%(2*PITCH) or y%(2*ROW): raise ValueError('off site '+cell)
        occupied[y].append((x,x+2*width))
        for p,boxes in pieces.items():
            pins=d.cells[cell][-1]
            if p in pins:
                net=pins[p]
                terminals+=1
            elif p in power: net=p
            else:
                net=cell+':'+p
                obstruct.add(net)
            for layer,(a,b,c,e) in boxes:
                if orient in ('FN','S'): a,c=width-c,width-a
                if orient in ('FS','S'): b,e=ROW-e,ROW-b
                add(layer,(x+2*a,y+2*b,x+2*c,y+2*e),net,cell+':'+p)
    for row in occupied.values():
        row.sort()
        if any(l[1]>r[0] for l,r in zip(row,row[1:])): raise ValueError('overlapping cells')
    for pin,info in ports.items():
        match=re.fullmatch(r'\+ NET (\w+) \+ DIRECTION (INPUT|OUTPUT) \+ USE SIGNAL\s+'
                           r'\+ PORT\s+\+ LAYER metal(\d+) \( (-?\d+) (-?\d+) \) \( (\d+) (\d+) \)\s+'
                           r'\+ (?:FIXED|PLACED) \( (\d+) (\d+) \) N',info)
        if not match or match[1]!=pin or match[2]!=d.ports[pin][0]: raise ValueError(('port',pin,info))
        layer,a,b,c,e,x,y=map(int,match.groups()[2:])
        add(layer,(a+x,b+y,c+x,e+y),pin,'PIN '+pin)
    vias={name:{l:tuple(2*z for z in rect) for l,rect in geometry.items() if l>0}
          for name,geometry in d.vias.items()}
    if re.search(r'(?m)^VIAS ',src):
        vias.update({name:generated_via(info) for name,info in section(src,'VIAS').items()})
    length=Counter()
    cuts=Counter()
    for net,info in {**power,**nets}.items():
        head,segments=info.split('+ ROUTED ')
        if net not in power:
            listed=[p if cell=='PIN' else cell+':'+p for cell,p in
                    re.findall(r'\( (\w+) (\w+) \)',head)]
            if sorted(listed)!=sorted(d.netpins[net]): raise ValueError(('wrong terminals',net))
        elif '( * '+net+' )' not in head: raise ValueError('unexpected rail terminals')
        for piece in re.split(r'\s+NEW ',segments):
            match=re.fullmatch(r'metal(\d+)(?: (\d+))?(?: \+ SHAPE \w+)? \( (\d+) (\d+) \) '
                               r'(?:\( (\d+|\*) (\d+|\*)(?: (\d+))? \)|(via[\d_]+))',piece.strip())
            if not match: raise ValueError(('unknown DEF route',piece))
            sl,sw,sx,sy,sz,sv,ext,via=match.groups()
            l,x,y=int(sl),int(sx),int(sy)
            if via:
                pads=vias[via]
                if set(pads)!={l,l+1}: raise ValueError('bad via layer '+piece)
                lower,upper=[add(m,(x+a,y+b,x+c,y+e),net,via) for m,(a,b,c,e) in pads.items()]
                parent[lower]=upper
                cuts['power' if net in power else 'signal']+=1
            else:
                w=int(sw)//2 if sw else d.layers[l][0]
                z=x if sz=='*' else int(sz)
                v=y if sv=='*' else int(sv)
                start=0 if sw else w
                end=int(ext) if ext else start
                if z<x or v<y:
                    x,y,z,v=z,v,x,y
                    start,end=end,start
                if z==x and v>y: box=(x-w,y-start,z+w,v+end)
                elif v==y and z>x: box=(x-start,y-w,z+end,v+w)
                else: raise ValueError(('unexpected route direction',piece))
                add(l,box,net,'wire')
                if net not in power: length['metal'+sl]+=abs(x-z)+abs(y-v)
    contacts=0
    for layer,items in shapes.items():
        active=[]
        for s in sorted(items,key=lambda t:t[0]):
            active=[p for p in active if p[2]>=s[0]]
            for p in active:
                if gap(p,s)!=(0,0): continue
                if p[4]!=s[4]: raise ValueError(('unexpected contact',layer,p,s))
                # A one-point corner touch is insufficient for a conductive link.
                if max(s[0],p[0])==min(s[2],p[2]) and max(s[1],p[1])==min(s[3],p[3]): continue
                parent[root(p[-1])]=root(s[-1])
                contacts+=1
            active.append(s)
    groups=defaultdict(set)
    for idx,net in enumerate(tags):
        if net not in obstruct: groups[net].add(root(idx))
    fragmented=[n for n,v in groups.items() if len(v)!=1]
    if fragmented or groups.keys()!=set(power)|set(nets):
        raise ValueError(('unconnected metal island',fragmented[:8]))
    return dict(signal_pins=terminals,ports=len(ports),signal_nets=len(nets),supply_nets=len(power),
                signal_vias=cuts['signal'],supply_via_stacks=cuts['power'],contacts=contacts,
                signal_length_um={k:v/2000 for k,v in sorted(length.items())},
                total_signal_length_um=sum(length.values())/2000,
                pin_map_errors=0,opens=0,shorts=0,placement_overlaps=0)
