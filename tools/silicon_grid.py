"""Independent IHP floorplan supply connectivity through routed rectangles and via arrays."""
from argparse import ArgumentParser
from array import array
from collections import Counter,defaultdict
from decimal import Decimal
import json
from pathlib import Path
import re

from .shared_common import ROOT,OUT,digest,write

FAB = ROOT/'build/silicon/fabric'
LOCAL = FAB.parent/'local'
LEF = ROOT/'build/silicon/pdk/catalog/ihp-sg13g2/libs.ref/sg13g2_sram/lef'
BLOCKS = {'2048x32':32,'2048x64':32,'1024x16':16,'256x64':20}
PE = 'ick_projection'
LAYERS = ['','Metal1','Metal2','Metal3','Metal4','Metal5','TopMetal1','TopMetal2']
PINS = {'VDD':'VDD','VDD!':'VDD','VDDARRAY!':'VDD','VSS':'VSS','VSS!':'VSS'}
USES = {'VDD':'POWER','VSS':'GROUND'}
ROUTE = re.compile(r'(?:\+ ROUTED|NEW) (\w+) (\d+)(?: \+ SHAPE \w+)? \( (\d+) (\d+) \) '
                   r'(?:\( (\d+) (\d+) \)|(via\w+))')
VIA = re.compile(r'- (via\w+) \+ VIARULE \w+ \+ CUTSIZE (\d+) (\d+) +\+ LAYERS (\w+) (\w+) (\w+) +'
                 r'\+ CUTSPACING (\d+) (\d+) +\+ ENCLOSURE (\d+) (\d+) (\d+) (\d+) +'
                 r'\+ ROWCOL (\d+) (\d+) +;')


def require(ok,message):
    if not ok:
        raise ValueError(message)


def units(v):
    num = Decimal(v)*1000
    require(num==int(num),'not integral nm')
    return int(num)


def via_spec(line):
    m = VIA.fullmatch(line.strip())
    require(m,'unsupported via')
    name,w,h,bot,cut,top,*values = m.groups()
    n = LAYERS.index(bot)
    require(LAYERS[n+1]==top and cut==(f'Via{n}' if n<5 else f'TopVia{n-4}'),'wrong via layer')
    sx,sy,lx,ly,ux,uy,rows,cols = map(int,values)
    dx = (cols-1)*sx+cols*int(w)
    dy = (rows-1)*sy+rows*int(h)
    require(min(dx,dy,rows,cols)>0 and dx%2==dy%2==0,'invalid cuts')
    return name,(n,rows*cols,(dx//2+lx,dy//2+ly),(dx//2+ux,dy//2+uy))


def read_lef(file):
    s = file.read_text()
    name, = re.findall(r'(?m)^MACRO (\w+)$',s)
    body = s.split('MACRO '+name+'\n')[1]
    wh, = re.findall(r'(?m)^  SIZE ([\d.]+) BY ([\d.]+) ;',body)
    w,h = map(units,wh)
    pins = {}
    for pin,defn in re.findall(r'(?ms)^  PIN (VDDARRAY!|VDD!?|VSS!?)\n(.*?)^  END \1$',body):
        require('USE '+USES[PINS[pin]]+' ;' in defn and 'DIRECTION INOUT' in defn,'pin type')
        rec = []
        for part in defn.split('LAYER ')[1:]:
            layer = LAYERS.index(part.split()[0])
            for box in re.findall(r'RECT\s+([\d.]+) ([\d.]+) ([\d.]+) ([\d.]+) ;',part):
                a,b,c,d = map(units,box)
                require(0<=a<c<=w and 0<=b<d<=h and layer in ((4,5) if name==PE else (4,)),
                        'pin outside block or wrong layer')
                rec.append((layer,a,b,c,d))
        require(len(rec)==defn.count('RECT ')>0 and pin not in pins and 'POLYGON' not in defn,'pin parse')
        pins[pin] = rec
    expected = {'VDD','VSS'} if name==PE else {'VDD!','VDDARRAY!','VSS!'}
    require(set(pins)==expected,'supply names changed')
    return name,(w,h,pins)


def transform(x,y,height,orient,rect):
    layer,a,b,c,d = rect
    require(orient in ('N','FS'),'unsupported orientation')
    if orient=='FS':
        b,d = height-d,height-b
    return layer,(x+a,y+b,x+c,y+d)


def tiles(layer,a,b,c,d):
    # Long axis 65.536 um. Short axis 4.096 um. Include any boundary touch.
    if layer in (4,6):
        a,b,c,d = b,a,d,c
    for i in range(a>>16,(c>>16)+1):
        for j in range(b>>12,(d>>12)+1):
            yield (layer,i,j)


class Grid:
    def __init__(self):
        self.box = []
        self.index = defaultdict(list)
        self.parent = []
        self.pin = {}
        self.touch = Counter()
        self.beyond = Counter()
        self.bridges = set()
        self.pads = defaultdict(list)

    def find(self,i):
        while self.parent[i]!=i:
            self.parent[i] = self.parent[self.parent[i]]
            i = self.parent[i]
        return i

    def join(self,i,j):
        self.parent[self.find(i)] = self.find(j)

    def add(self,net,layer,rect,pin=None):
        a,b,c,d = rect
        require(a<c and b<d,'empty supply shape')
        cur = len(self.parent)
        self.parent.append(cur)
        self.box.append((net,layer,a,b,c,d))
        if pin:
            self.pin[cur] = pin
        for key in tiles(layer,a,b,c,d):
            for j in self.index[key]:
                other,_,u,v,w,z = self.box[j]
                if c<u or a>w or d<v or b>z:
                    continue
                require(net==other,f'supply short on {layer} at {a},{b}')
                if min(c,w)>max(a,u) or min(d,z)>max(b,v):
                    self.join(cur,j)
            self.index[key].append(cur)

    def contact(self,net,layer,x,y,pad):
        dx,dy = pad
        a,b,c,d = x-dx,y-dy,x+dx,y+dy
        matched = []
        full = False
        for key in tiles(layer,a,b,c,d):
            for j in self.index.get(key,()):
                other,_,u,v,w,z = self.box[j]
                if c<u or a>w or d<v or b>z:
                    continue
                require(other==net,f'via shorts {other} with {net} at {layer}/{x},{y}')
                if u<=x<=w and v<=y<=z and j not in matched:
                    matched.append(j)
                    full |= u<=a and b>=v and c<=w and d<=z
        require(matched, f'unlanded via {net} on {layer} at {x},{y}')
        for j in matched:
            self.touch[j] += 1
            if j!=matched[0]:
                self.join(j,matched[0])
        if not full:
            self.beyond[layer] += 1
            # Retain exceptional pad metal to test for contact with another such pad.
            for key in tiles(layer,a,b,c,d):
                for other,u,v,w,z in self.pads[key]:
                    require(other==net or c<u or a>w or d<v or b>z,'via pad short')
                self.pads[key].append((net,a,b,c,d))
        return matched[0]


def parse_def(file,lefs):
    g = Grid()
    counts = Counter()
    orient = Counter()
    vias,points = {},defaultdict(lambda:array('Q'))
    headers = {'VDD':'( PIN VDD ) ( * VDD ) ( * VDDARRAY! ) ( * VDD! ) + USE POWER',
               'VSS':'( PIN VSS ) ( * VSS ) ( * VSS! ) + USE GROUND'}
    external = defaultdict(set)
    found = set()
    with file.open() as f:
        first = ''.join(next(f) for _ in range(6))
        require('UNITS DISTANCE MICRONS 1000 ;' in first,'unexpected geometry scale')
        for line in f:
            if line.startswith('VIAS '):
                for _ in range(int(line.split()[1])):
                    name,rule = via_spec(next(f))
                    vias[name] = rule
                require(next(f).strip()=='END VIAS','via table')
            elif line.startswith('COMPONENTS '):
                for _ in range(int(line.split()[1])):
                    txt = next(f)
                    cells = txt.split()
                    if cells[2] not in lefs:
                        continue
                    m = re.fullmatch(r'- (\S+) (\S+) \+ FIXED \( (\d+) (\d+) \) (\w+) ;',txt.strip())
                    require(m,'not fixed')
                    inst,kind,x,y,o = m.groups()
                    counts[kind] += 1
                    orient[o] += 1
                    w,h,pins = lefs[kind]
                    for pin,rects in pins.items():
                        for rect in rects:
                            layer,box = transform(int(x),int(y),h,o,rect)
                            g.add(PINS[pin],layer,box,(inst,kind,pin))
                require(next(f).strip()=='END COMPONENTS','component table')
            elif line.startswith(('    - VDD + NET ','    - VSS + NET ')):
                net = line.split()[1]
                require(line.strip()==f'- {net} + NET {net} + SPECIAL + DIRECTION INOUT + USE '+USES[net],
                        'missing supply port')
                batch = []
                for part in f:
                    if '+ FIXED' in part:
                        x,y = map(int,part.split()[3:5])
                        require(part.endswith(' N ;\n'),'port orientation')
                        external[net].update((l,x+a,y+b,x+c,y+d) for l,a,b,c,d in batch)
                        break
                    if '+ LAYER' in part:
                        fields = part.split()
                        batch.append((LAYERS.index(fields[2]),*map(int,fields[4:6]),*map(int,fields[8:10])))
            elif line.startswith('SPECIALNETS '):
                require(line.strip()=='SPECIALNETS 2 ;','wrong supply count')
                break
        for line in f:
            if line.startswith('END SPECIALNETS'):
                break
            if line.startswith('    - '):
                _,net,header = line.strip().split(' ',2)
                require(net not in found and headers[net]==header,'wrong VDD, VDDARRAY or VSS binding')
                found.add(net)
                continue
            route = line.strip().removesuffix(' ;')
            m = ROUTE.fullmatch(route)
            require(m,'unsupported DEF route '+route[:100])
            name,w,x,y,u,v,via = m.groups()
            l = LAYERS.index(name)
            x,y,w = map(int,(x,y,w))
            if via:
                require(w==0 and vias[via][0]==l,'wrong via landing layer')
                points[net,via].append((x<<32)|y)
            else:
                u,v = int(u),int(v)
                require(w>0 and w%2==0 and (x==u)!=(y==v),'bad stripe')
                r = w//2
                if l in (4,6) and x==u:
                    box = (x-r,min(y,v),x+r,max(y,v))
                elif l in (1,5,7) and y==v:
                    box = (min(x,u),y-r,max(x,u),y+r)
                else:
                    raise ValueError('stripe orientation')
                g.add(net,l,box)
    require(found==set(headers),'supply header')
    for net in found:
        require({(l,*box) for n,l,*box in g.box if n==net and l>=6}==external[net],
                'supply top pin not aligned')
    return g,vias,points,counts,orient


def connect(g,vias,points):
    result = {}
    for net in USES:
        counts,cuts = Counter(),Counter()
        stacks = {}
        for layer in (1,2,3):
            tag, = [k for (n,k) in points if n==net and vias[k][0]==layer]
            stacks[layer] = set(points[net,tag])
            require(len(stacks[layer])==len(points[net,tag]),'duplicate stack')
        require(stacks[1]==stacks[2]==stacks[3],'incomplete M1 to M4 stack')
        via3, = [v for v in vias.values() if v[0]==3]
        for (rail,tag),coords in points.items():
            if rail!=net:
                continue
            layer,n,bot,top = vias[tag]
            counts[str(layer)] += len(coords)
            cuts[str(layer)] += len(coords)*n
            if layer in (2,3):
                continue
            hi = 4 if layer==1 else layer+1
            if layer==1:
                top = via3[3]
            for code in coords:
                x,y = code>>32,code&0xffffffff
                u = g.contact(net,layer,x,y,bot)
                v = g.contact(net,hi,x,y,top)
                g.join(u,v)
                if layer==4:
                    g.bridges.add((u,v))
        result[net] = dict(arrays=dict(counts),cuts=dict(cuts))
    return result


def gaps(g):
    """Find positive-area M4/M5 crossings on the same rail without a via."""
    from bisect import bisect_left
    horizontal = sorted((b,j) for j,(_,l,a,b,c,d) in enumerate(g.box) if l==5)
    starts = [b for b,_ in horizontal]
    height = max(g.box[j][5]-b for b,j in horizontal)
    gap = []
    count = 0
    for i,(net,l,a,b,c,d) in enumerate(g.box):
        if l!=4:
            continue
        for _,j in horizontal[bisect_left(starts,b-height):bisect_left(starts,d)]:
            rail,_,u,v,w,z = g.box[j]
            if net!=rail or a>=w or c<=u or b>=z:
                continue
            count += 1
            if (i,j) not in g.bridges:
                gap.append(dict(net=net,xy_nm=[max(a,u),max(b,v),min(c,w),min(d,z)],
                                macro=i in g.pin or j in g.pin,
                                connected=g.find(i)==g.find(j)))
    return count,sorted(gap,key=lambda s:s['xy_nm'])


def load(directory=FAB,lef=LEF):
    paths = [lef/f'RM_IHPSG13_1P_{k}_c2_bm_bist.lef' for k in BLOCKS]+[directory/'partition.lef']
    lefs = dict(read_lef(p) for p in paths)
    sources = {p.name:digest(p) for p in paths+[directory/'floor.def']}
    g,v,p,c,o = parse_def(directory/'floor.def',lefs)
    expected = {f'RM_IHPSG13_1P_{k}_c2_bm_bist':n for k,n in BLOCKS.items()}
    expected[PE] = 16
    require(c==expected,'macro count changed')
    return g,v,p,dict(sources=sources,blocks=dict(c),orientations=dict(o))


def analyze(directory=FAB,lef=LEF):
    g,v,p,summary = load(directory,lef)
    rails = connect(g,v,p)
    crossings,missing = gaps(g)
    for net,rec in rails.items():
        idx = [i for i,r in enumerate(g.box) if r[0]==net]
        rec.update(components=len({g.find(i) for i in idx}),rectangles=len(idx),
                   macro_rectangles=sum(i in g.pin for i in idx))
    inventory = defaultdict(Counter)
    for i,(inst,kind,pin) in g.pin.items():
        require(g.touch[i]>0,'missing via on '+inst+'/'+pin)
        inventory[pin,kind,g.box[i][1]][g.touch[i]] += 1
    meta = [dict(pin=pin,cell=kind,layer=l,count=sum(h.values()),min_contacts=min(h),
                 histogram={str(k):n for k,n in sorted(h.items())}) for (pin,kind,l),h in sorted(inventory.items())]
    return dict(**summary,rails=rails,terminals=meta,contacts_beyond_metal=dict(g.beyond),
                m4_m5_crossings=crossings,omitted_crossings=missing,
                script_sha256=digest(Path(__file__)),pin_to_net=PINS,signoff=False)


def verify_grid(report):
    require(report['script_sha256']==digest(Path(__file__)) and not report['signoff'] and
            report['pin_to_net']==PINS and set(report['rails'])==set(USES),'stale grid evidence')
    require(report['blocks'][PE]==16 and sum(report['blocks'].values())==116 and
            report['orientations']=={'N':58,'FS':58} and not report['contacts_beyond_metal'],
            'bad supply or block geometry')
    for net,rec in report['rails'].items():
        require(rec['components']==1 and rec['arrays']['1']==rec['arrays']['2']==rec['arrays']['3']
                and all(rec['cuts'][str(k)]>=rec['arrays'][str(k)]>0 for k in range(1,7)),
                'incomplete supply or via stacks')
        rows = [r for r in report['terminals'] if PINS[r['pin']]==net]
        require(sum(r['count'] for r in rows)==rec['macro_rectangles'],'incorrect pin count')
        for r in rows:
            require(r['min_contacts']==min(map(int,r['histogram']))>0 and
                    sum(r['histogram'].values())==r['count'],'unconnected macro')
    misses = report['omitted_crossings']
    require(all(x['connected'] and not x['macro'] for x in misses) and
            report['m4_m5_crossings']==sum(x['arrays']['4'] for x in report['rails'].values())+len(misses),
            'unaccounted M4/M5 crossing')
    return True


if __name__=='__main__':
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--directory',type=Path)
    parser.add_argument('--local',action='store_true')
    parser.add_argument('--lef',type=Path,default=LEF)
    parser.add_argument('--verify',action='store_true')
    args = parser.parse_args()
    target = OUT/('silicon_local_grid.json' if args.local else 'silicon_grid.json')
    directory = args.directory or (LOCAL if args.local else FAB)
    obj = json.loads(target.read_text()) if args.verify else analyze(directory,args.lef)
    print(obj['rails'],obj['m4_m5_crossings'],len(obj['omitted_crossings']),obj['omitted_crossings'][:3])
    verify_grid(obj)
    if not args.verify:
        write(target,obj)
