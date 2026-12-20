"""Check the M1/M4/M7 supply grid of the nine-macro activation store.

This is an independent geometric check of the OpenROAD DEF special nets and
FakeRAM M4 pin rectangles. It does not model IR drop, electromigration, or
individual standard cell pin contacts. Reject unsupported geometry explicitly.
"""
import argparse
from collections import Counter, defaultdict
from decimal import Decimal
from hashlib import sha256
import heapq
import json
from pathlib import Path
import re

from .physical07_verify import generated_via, section


SUPPLIES={'VDD':'POWER','VSS':'GROUND'}
ROUTE=re.compile(r'metal(\d+) (\d+) \+ SHAPE (STRIPE|FOLLOWPIN) \( (\d+) (\d+) \) '
                 r'(?:\( (\d+) (\d+) \)|(via[\d_]+))')


def macro_rails(src,lef,units,expected):
    name,=re.findall(r'(?m)^MACRO (\S+)$',lef)
    size,=re.findall(r'(?m)^\s*SIZE ([.\d]+) BY ([.\d]+) ;',lef)

    def dbu(value):
        v=Decimal(value)*units
        if v!=int(v): raise ValueError('off-grid macro pin')
        return int(v)

    width,height=map(dbu,size)
    body=src.split('\nCOMPONENTS ',1)[1].split('\nEND COMPONENTS',1)[0]
    rows=re.findall(r'(?m)^\s*- (\S+) '+re.escape(name)+r' (.*?);',body)
    if len(rows)!=expected or len(dict(rows))!=expected: raise ValueError('wrong macro inventory')
    locations=[]
    for key,text in rows:
        match=re.fullmatch(r'\+ (?:FIXED|PLACED) \( (\d+) (\d+) \) (N|FN|FS|S)',text.strip())
        if not match: raise ValueError('unsupported macro orientation '+key)
        x,y,ori=match.groups()
        x,y=int(x),int(y)
        if any(x<u+width and u<x+width and y<v+height and v<y+height for u,v,_ in locations):
            raise ValueError('macro overlap')
        locations.append((x,y,ori))

    stripes=defaultdict(list)
    for net,use in SUPPLIES.items():
        body,=re.findall(r'(?ms)^  PIN '+net+r'\n(.*?)^  END '+net+'$',lef)
        if not re.fullmatch(r'\s*DIRECTION INOUT ;\s*USE '+use+r' ;\s*PORT\s+LAYER metal4 ;'
                            r'(?:\s+RECT(?: [\d.]+){4} ;)+\s+END\s*',body):
            raise ValueError('unsupported macro supply pin '+net)
        rects=re.findall(r'RECT ([\d.]+) ([\d.]+) ([\d.]+) ([\d.]+) ;',body)
        if name=='fakeram45_128x256' and len(rects)!=33: raise ValueError('missing macro stripes')
        for x,y,ori in locations:
            for values in rects:
                a,b,c,e=map(dbu,values)
                if not (0<=a<c<=width and 0<=b<e<=height): raise ValueError('invalid M4 pin')
                if ori in ('S','FN'): a,c=width-c,width-a
                if ori in ('S','FS'): b,e=height-e,height-b
                stripes[net].append((x+a,y+b,x+c,y+e))
    return name,stripes


def inspect_rail(net,body,pins,vias,shapes):
    header,route=body.split('+ ROUTED ',1)
    if header.strip()!=f'( * {net} ) + USE {SUPPLIES[net]}':
        raise ValueError('wrong DEF global connection '+net)
    rails=defaultdict(list)
    stacks=defaultdict(set)
    counts=Counter()
    parent=[]

    def root(i):
        while parent[i]!=i:
            parent[i]=parent[parent[i]]
            i=parent[i]
        return i

    def rail(layer,box):
        a,b,c,e=box
        if layer==4: a,b,c,e=b,a,e,c
        if b>=e or a>=c or (b+e)%2: raise ValueError('invalid supply rectangle')
        rails[layer,(b+e)//2].append((a,c,len(parent)))
        counts['metal'+str(layer)]+=1
        parent.append(len(parent))
        shapes[layer].append((*box,net))

    for box in pins: rail(4,box)
    for part in re.split(r'\s+NEW ',route):
        m=ROUTE.fullmatch(part.strip())
        if not m: raise ValueError('unsupported PDN route '+part[:90])
        l,w,kind,x,y,z,v,via=m.groups()
        l,w,x,y=map(int,(l,w,x,y))
        if via:
            pads=vias.get(via,{})
            if w or set(pads)!={l,l+1} or not 1<=l<=6 or (x,y) in stacks[l]:
                raise ValueError('bad or duplicate via '+via)
            stacks[l].add((x,y))
            for layer,(a,b,c,e) in pads.items():
                if not (a<0<c and b<0<e): raise ValueError('missing via landing')
                shapes[layer].append((x+a,y+b,x+c,y+e,net))
        else:
            z,v=int(z),int(v)
            if w<=0 or w%2: raise ValueError('invalid rail width')
            r=w//2
            if l==4 and x==z: rail(l,(x-r,min(y,v),x+r,max(y,v)))
            elif l in (1,7) and y==v: rail(l,(min(x,z),y-r,max(x,z),y+r))
            else: raise ValueError('unexpected rail direction')

    # Require a complete stack, anchored by its center at both terminal
    # layers. A PG pin may not rely on an implicit connection inside a macro.
    if not (stacks[1]==stacks[2]==stacks[3] and stacks[4]==stacks[5]==stacks[6]):
        raise ValueError('broken via stack on '+net)
    if not stacks[1] or not stacks[4]: raise ValueError('missing supply tiers')
    contacts=[0]*len(pins)
    for l,points in ((1,stacks[1]),(7,stacks[4])):
        for x,y in points:
            horiz=[i for a,c,i in rails[l,y] if a<=x<=c]
            vert=[i for b,e,i in rails[4,x] if b<=y<=e]
            if len(horiz)!=1 or len(vert)!=1:
                raise ValueError(f'{net} stack at {x},{y} lacks unique rail landings')
            i,j=horiz[0],vert[0]
            parent[root(i)]=root(j)
            if j<len(pins) and l==7: contacts[j]+=1
    hist=Counter(contacts)
    components=len({root(i) for i in range(len(parent))})
    return dict(segments=len(parent),segments_by_layer=dict(sorted(counts.items())),
                components=components,via_stacks=len(stacks[1])+len(stacks[4]),
                m1_m4_stacks=len(stacks[1]),m4_m7_stacks=len(stacks[4]),
                unmatched_via_centers=0,macro_stripes=len(contacts),macro_min_stacks=min(contacts),
                macro_stack_histogram={str(k):v for k,v in sorted(hist.items())},
                connected=components==1 and min(contacts)>0)


def check_polarity(shapes):
    # Sweep parallel to the short dimension of the routing shapes.
    for l,boxes in shapes.items():
        if l in (1,7): boxes=[(b,a,e,c,n) for a,b,c,e,n in boxes]
        active={n:{} for n in SUPPLIES}
        ends=[]
        for i,(a,b,c,e,n) in enumerate(sorted(boxes)):
            while ends and ends[0][0]<a:
                _,j,net=heapq.heappop(ends)
                del active[net][j]
            other='VSS' if n=='VDD' else 'VDD'
            if any(b<=v and u<=e for u,v in active[other].values()):
                raise ValueError(f'VDD/VSS contact on metal{l}')
            active[n][i]=(b,e)
            heapq.heappush(ends,(c,i,n))


def inspect(src,lef,expected_macros=9):
    units,=map(int,re.findall(r'(?m)^UNITS DISTANCE MICRONS (\d+) ;$',src))
    name,pins=macro_rails(src,lef,units,expected_macros)
    special=section(src,'SPECIALNETS')
    if set(special)!=set(SUPPLIES): raise ValueError('expected exactly VDD and VSS')
    vias={key:generated_via(body) for key,body in section(src,'VIAS').items()}
    shapes=defaultdict(list)
    rails={n:inspect_rail(n,special[n],pins[n],vias,shapes) for n in SUPPLIES}
    check_polarity(shapes)
    return dict(signoff=False,method='M1/M4/M7 rails, stack centers, macro M4 pins and metal polarity',
                dbu_per_um=units,macro_name=name,macro_count=expected_macros,rails=rails,
                supply_shorts=0,connected=all(r['connected'] for r in rails.values()))


def audit(def_path,lef_path):
    de,le=Path(def_path).read_bytes(),Path(lef_path).read_bytes()
    result=inspect(de.decode(),le.decode())
    result.update(def_sha256=sha256(de).hexdigest(),lef_sha256=sha256(le).hexdigest(),
                  script_sha256=sha256(Path(__file__).read_bytes()).hexdigest(),
                  verifier_sha256=sha256(Path(__file__).with_name('physical07_verify.py').read_bytes()).hexdigest())
    return result


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--def',dest='layout',type=Path,required=True)
    p.add_argument('--lef',type=Path,required=True)
    p.add_argument('--out',type=Path,required=True)
    a=p.parse_args()
    if a.out.resolve() in (a.layout.resolve(),a.lef.resolve()): p.error('output aliases an input')
    try:
        result=audit(a.layout,a.lef)
    except ValueError as e: p.error(str(e))
    a.out.parent.mkdir(parents=True,exist_ok=True)
    text=json.dumps(result,ensure_ascii=False,allow_nan=False,indent=2)+'\n'
    a.out.write_text(text)
    print(text,end='')
    if not result['connected']: raise SystemExit(1)


if __name__=='__main__':
    main()
