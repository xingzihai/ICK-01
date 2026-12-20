"""Measure SG13G2 SRAM outlines and compare discrete, independently ported layouts."""
import argparse
from collections import Counter, defaultdict
from decimal import Decimal
from functools import lru_cache
from hashlib import sha256
from itertools import product
import json
from pathlib import Path
import re
import struct

from .shared_common import ROOT, OUT, digest, write

PDK = ROOT/'build/silicon/pdk/catalog/ihp-sg13g2/libs.ref/sg13g2_sram'
SHAPES = ('256x16','256x64','1024x16','1024x32','1024x64','2048x32','2048x64')
DIMS = {name:tuple(map(int,name.split('x'))) for name in SHAPES}
MARKER = (189,4)
GROUPS = 8
SLOTS = 2*GROUPS
LOGICAL = SLOTS*(4096*12+512*2)+256*128+32*32


def require(condition, message):
    if not condition:
        raise ValueError(message)


def real8(raw):
    """GDSII base-16 real, not IEEE binary64."""
    require(len(raw)==8,'invalid REAL8')
    sign=-1 if raw[0]&128 else 1
    return sign*int.from_bytes(raw[1:],'big')*16.**((raw[0]&127)-64)/2**56


def records(blob):
    pos=0
    while pos<len(blob):
        n,tag,kind=struct.unpack_from('>HBB',blob,pos)
        require(n>=4 and not n%2 and pos+n<=len(blob),'truncated GDS record')
        payload=blob[pos+4:pos+n]
        pos+=n
        yield tag,kind,payload
        if tag==4:
            require(not any(blob[pos:]),'nonzero padding after ENDLIB')
            return
    raise ValueError('missing ENDLIB')


def union(boxes):
    require(boxes,'empty structure')
    return (min(b[0] for b in boxes),min(b[1] for b in boxes),
            max(b[2] for b in boxes),max(b[3] for b in boxes))


def point_bounds(points):
    xx,yy=zip(*points)
    return min(xx),min(yy),max(xx),max(yy)


def corners(box):
    return tuple(product(box[::2],box[1::2]))


def transform(point,turn,mirror):
    x,y=point
    if mirror: y=-y
    return ((x,y),(-y,x),(-x,-y),(y,-x))[turn]


def path_box(item,xy):
    # These seven files contain Manhattan, flush-ended PATHs.
    width=int.from_bytes(item[15],'big',signed=True)
    require(width>0 and width%2==0 and not any(item.get(33,b'')),'unsupported path style')
    r=width//2
    strips=[]
    for (x,y),(u,v) in zip(xy,xy[1:]):
        require(x==u or y==v,'non-Manhattan path')
        if x==u: strips.append((x-r,min(y,v),x+r,max(y,v)))
        else: strips.append((min(x,u),y-r,max(x,u),y+r))
    return union(strips)


def referenced_box(item,xy,child):
    flags=int.from_bytes(item.get(26,b''),'big')
    angle=real8(item[28]) if 28 in item else 0
    require(flags in (0,32768) and angle in (0,90,180,270) and 27 not in item,
            'unsupported GDS transformation')
    cb=point_bounds(transform(p,int(angle//90),bool(flags)) for p in corners(child))
    # AREF vectors run to one pitch past the final instance. The endpoints
    # are expressed in parent coordinates and must not be rotated again.
    x,y=xy[0]
    if item[0]==11:
        cols,rows=struct.unpack('>HH',item[19])
        def offset(point,count):
            u,v=point
            require(count and (u-x)%count==0 and (v-y)%count==0,'fractional pitch')
            return (u-x)//count*(count-1),(v-y)//count*(count-1)
        a,b=offset(xy[1],cols)
        c,d=offset(xy[2],rows)
        shifts=[(x,y),(x+a,y+b),(x+c,y+d),(x+a+c,y+b+d)]
    else:
        shifts=[(x,y)]
    low_x,low_y,high_x,high_y=point_bounds(shifts)
    return [cb[0]+low_x,cb[1]+low_y,cb[2]+high_x,cb[3]+high_y]


def gds(blob):
    """Read the deliberately limited GDSII subset in the pinned SRAM library."""
    cells={}
    referenced=set()
    units=None
    name=None
    item=None
    counts=Counter()
    for tag,kind,raw in records(blob):
        counts[tag]+=1
        if tag==3:
            require(len(raw)==16 and units is None,'units')
            units=real8(raw[8:])*1e9
            require(abs(units-1)<1e-10,'expected nanometre database grid')
        elif tag==6:
            name=raw.rstrip(b'\0').decode('ascii')
            require(name not in cells,'duplicate structure')
            cells[name]=[]
        elif tag==7:
            require(item is None,'truncated element')
            name=None
        elif tag in (8,9,10,11,12):
            require(item is None and name is not None,'nested GDS element')
            item={0:tag}
        elif tag==17:
            require(item is not None and 16 in item,'element lacks coordinates')
            if item[0]!=12:
                cells[name].append(item)
            item=None
        elif tag==18:
            item[tag]=raw.rstrip(b'\0').decode('ascii')
            referenced.add(item[tag])
        elif tag in (13,14,15,16,19,26,27,28,33):
            require(item is not None and tag not in item,'unexpected element field')
            item[tag]=raw
        elif tag not in (0,1,2,4,5,22,23,25,43,44):
            raise ValueError('unsupported GDS record '+str(tag))
    require(units is not None and referenced<=cells.keys() and name is None,'bad GDS library')
    root,=set(cells)-referenced
    marker=[]
    @lru_cache(None)
    def bounds(cell):
        boxes=defaultdict(list)
        for e in cells[cell]:
            nums=struct.unpack('>'+'i'*(len(e[16])//4),e[16])
            xy=list(zip(nums[::2],nums[1::2],strict=True))
            if e[0] in (8,9):
                layer=tuple(int.from_bytes(e[k],'big') for k in (13,14))
            if e[0]==8:
                require(len(xy)>=4 and xy[0]==xy[-1],'open boundary')
                box=point_bounds(xy)
                if cell==root and layer==MARKER:
                    require(len(xy)==5 and set(xy)==set(corners(box)) and all(
                        a[0]==b[0] or a[1]==b[1] for a,b in zip(xy,xy[1:])),'nonrectangular marker')
                    marker.append(box)
                else:
                    boxes[layer].append(box)
            elif e[0]==9:
                boxes[layer].append(path_box(e,xy))
            else:
                require(len(xy)==(1 if e[0]==10 else 3),'reference geometry')
                for layer,child in bounds(e[18]).items():
                    boxes[layer].append(referenced_box(e,xy,child))
        return {key:union(values) for key,values in boxes.items()}
    layers=bounds(root)
    geometry=union(list(layers.values()))
    low={f'{k}/{purpose}':list(box) for (k,purpose),box in sorted(layers.items()) if box[1]<0}
    outline,=marker
    require(bounds.cache_info().currsize==len(cells),'orphan structure')
    return dict(top=root,dbu_nm=round(units),structures=len(cells),sref=counts[10],aref=counts[11],
                empty_structures=sorted(k for k,v in cells.items() if not v),
                outline_nm=list(outline),other_shapes_nm=list(geometry),below_zero_nm=low)


def lef(text):
    name,=re.findall(r'(?m)^MACRO (\S+)$',text)
    origin,=re.findall(r'(?m)^\s*ORIGIN\s+(\S+)\s+(\S+)\s*;',text)
    dimensions,=re.findall(r'(?m)^\s*SIZE\s+(\S+)\s+BY\s+(\S+)\s*;',text)
    require(all(Decimal(x)==0 for x in origin),'unexpected LEF origin')
    size=[Decimal(x)*1000 for x in dimensions]
    require(all(x==int(x) and x>0 for x in size),'LEF grid')
    return name,[0,0,*map(int,size)]


def catalog(pdk):
    result={}
    for shape in SHAPES:
        name='RM_IHPSG13_1P_'+shape+'_c2_bm_bist'
        layout=pdk/'gds'/(name+'.gds')
        abstract=pdk/'lef'/(name+'.lef')
        raw=layout.read_bytes()
        data=abstract.read_bytes()
        geom=gds(raw)
        macro,box=lef(data.decode())
        require(geom['top']==macro==name,'SRAM top name mismatch')
        envelope=list(union([geom['outline_nm'],geom['other_shapes_nm'],box]))
        result[shape]=dict(**geom,lef_nm=box,envelope_nm=envelope,
            outline_matches_lef=geom['outline_nm']==box,
            other_shapes_inside_lef=list(union([geom['other_shapes_nm'],box]))==box,
            lef_sha256=sha256(data).hexdigest(),gds_sha256=sha256(raw).hexdigest())
    return result


def fingerprint(data):
    return sha256(json.dumps(data,sort_keys=True,separators=(',',':')).encode()).hexdigest()

# This freezes both the seven LEF/GDS byte hashes and the normalized geometry.
# The portable checker must not silently accept a replacement SRAM release.
LOCK='feace3926287eebd6f918ab9cbc0dd218d2bc1a40a9b53bfedd9e1b2cccaaba4'


def columns(width,shapes):
    """Partition a word into unordered columns, with no padded data bits."""
    if not width:
        yield ()
        return
    for i,key in enumerate(shapes):
        bits=DIMS[key][1]
        if bits<=width:
            for rest in columns(width-bits,shapes[i:]):
                yield (key,)+rest


def area_nm2(b):
    return (b[2]-b[0])*(b[3]-b[1])


def part(data,depth,width,replicas,cols):
    # Stack pages vertically in each column. A matching page per column
    # supplies one row in one cycle, without sharing a port across clients.
    require(sum(DIMS[c][1] for c in cols)==width,'word width')
    counts=Counter()
    mux=0
    for c in cols:
        rows,bits=DIMS[c]
        pages=(depth+rows-1)//rows
        counts[c]+=pages*replicas
        mux+=(pages-1)*bits*replicas
    def cost(field):
        return sum(k*area_nm2(data[c][field]) for c,k in counts.items())
    return dict(columns=dict(sorted(Counter(cols).items())),instances=dict(sorted(counts.items())),
                count=sum(counts.values()),active=len(cols),mux=mux,
                physical_B=sum(n*DIMS[c][0]*DIMS[c][1]//8 for c,n in counts.items()),
                lef_nm2=cost('lef_nm'),envelope_nm2=cost('envelope_nm'))


def combine(design):
    code,scales,acts,ascales=design
    def total(k):
        return sum(p[k] for p in design)
    amounts=Counter()
    for p in design: amounts.update(p['instances'])
    wr=GROUPS*(code['active']+scales['active'])
    a=acts['active']+ascales['active']
    return dict(w_columns=code['columns'],scale_columns=scales['columns'],a_columns=acts['columns'],
                a_scale_columns=ascales['columns'],instances=dict(sorted(amounts.items())),
                macros=total('count'),logical_B=LOGICAL,physical_B=total('physical_B'),
                spare_B=total('physical_B')-LOGICAL,lef_um2=round(total('lef_nm2')/1e6,6),
                envelope_um2=round(total('envelope_nm2')/1e6,6),
                output_page_mux_equiv_bits=total('mux'),
                read_nonhead=GROUPS*code['active']+acts['active'],read_head=wr+a,
                peak_head_with_spare_write=2*wr+a)


def explore(data):
    require(fingerprint(data)==LOCK,'unreviewed IHP SRAM catalog or geometry')
    choices=[list(columns(96,SHAPES)),[('1024x16',),('256x16',)],
             list(columns(1024,SHAPES[:2])),list(columns(256,SHAPES[:2]))]
    geometry=[(4096,96,SLOTS),(512,16,SLOTS),(256,1024,1),(32,256,1)]
    options=[{cols:part(data,*spec,cols) for cols in group}
             for group,spec in zip(choices,geometry,strict=True)]
    def selected(w=('2048x32','2048x64'),s='1024x16',a='256x64',t='256x64'):
        keys=(w,(s,),(a,)*(1024//DIMS[a][1]),(t,)*(256//DIMS[t][1]))
        return combine([lib[key] for lib,key in zip(options,keys,strict=True)])
    results={'current':selected(),'split_scale':selected(s='256x16'),
             'legacy_pages':selected(('1024x32',)*3),'four_pages_mixed':selected(('1024x32','1024x64')),
             'three_columns':selected(('2048x32',)*3),
             'narrow_a_scales':selected(t='256x16'),'narrow_a_codes':selected(a='256x16')}
    count=0
    front={}
    for design in product(*(o.values() for o in options)):
        count+=1
        n=sum(p['count'] for p in design)
        key=tuple(sum(p[k] for p in design) for k in ('lef_nm2','envelope_nm2','mux'))
        if n not in front or key<front[n][0]:
            front[n]=(key,design)
    pareto=[]
    for n,(cost,design) in sorted(front.items()):
        if not pareto or cost[0]<best:
            best=cost[0]
            pareto.append(combine(design))
    current=results['current']
    split=results['split_scale']
    require(current['macros']==100 and current['physical_B']==840*1024 and
            split['macros']==116 and split['physical_B']==824*1024,'W scale count')
    require(split==pareto[-1] and current==pareto[0],'unexpected area ordering')
    return dict(source_sha256={'tools/silicon_capacity.py':digest(Path(__file__))},
                catalog_sha256=LOCK,catalog=data,top_rectangle_layer=list(MARKER),
                top_outline_mismatches=[k for k in SHAPES if not data[k]['outline_matches_lef']],
                outside_lef=[k for k in SHAPES if not data[k]['other_shapes_inside_lef']],
                clusters=GROUPS,slots=SLOTS,combinations=count,
                alternatives_per_memory=dict(zip(('w_code','w_scale','a_code','a_scale'),
                                                   map(len,options),strict=True)),
                cases=results,area_macro_frontier=pareto,
                split_saves_um2=round(current['lef_um2']-split['lef_um2'],6),
                split_extra_output_mux_bits=split['output_page_mux_equiv_bits']-current['output_page_mux_equiv_bits'],
                invalid_shared_w_scale=dict(shape='1024x16',macros_per_cluster=1,
                    same_cycle_read_address=0,same_cycle_spare_write_address=512,
                    required_ports=2,available_ports=1),
                invalid_serial_a_scale=dict(one_macro_width_bits=64,first_read_bits=256),
                includes_select_logic=False,includes_placement=False,signoff=False)


def verify_capacity(r):
    """Recompute geometry-derived choices from the package without any PDK files."""
    require(r==explore(r['catalog']),'stale SRAM capacity report')
    return True


def report(pdk=PDK):
    result=explore(catalog(pdk))
    verify_capacity(result)
    return result


if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--pdk',type=Path,default=PDK)
    args=ap.parse_args()
    result=report(args.pdk)
    write(OUT/'silicon_capacity.json',result)
    for name,row in result['cases'].items():
        print(name,row['macros'],row['lef_um2'],row['envelope_um2'])
