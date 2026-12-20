"""Nangate45 dedicated inter-cluster M7 lane assignment, not detailed P&R."""
from math import ceil, isfinite

BITS = 1280
HEIGHT = 1400
CLUSTER = 528
COLUMN = 176
TAP = 12.04
PITCH = .80
OFFSET = .07
# Per micrometer; ORFS setRC.tcl kOhm and fF, converted to Ohm and fF.
RC = {'M7': (.187501, .117491), 'M5': (1.5, .109256)}
AREA = dict(zip(['BUF_X'+str(x) for x in (1,2,4,8,16,32)],
                [.798,1.064,1.862,3.458,6.65,13.034]))


def topology(n, mode, *, spacing_um=320, buffer='BUF_X8'):
    """One bit/single source. Multiply private trees by n. See docs/shared_route.md."""
    if type(n) is not int or n not in (1,2,4,8) or mode not in ('private','shared'):
        raise ValueError('unsupported cluster arrangement')
    if (not isfinite(spacing_um) or spacing_um<100 or buffer not in AREA):
        raise ValueError('unsupported repeater constraint')
    fan = n if mode=='shared' else 1
    tree={'root':[]}

    def edge(start,distance,dst=None,metal='M7'):
        if dst is None:
            dst='b'+str(len(tree)-1)
            tree[dst]=[]
        r,c=RC[metal]
        tree[start].append(dict(dst=dst,length_um=distance,r_ohm=distance*r,c_ff=distance*c))
        return dst

    for side in range(1 if fan==1 else 2):
        start='root'
        if side:
            start=edge(start,COLUMN)
        steps=max(1,ceil(CLUSTER/spacing_um))
        count=max(1,fan//2)
        for i in range(count):
            distance=COLUMN+40 if not i else CLUSTER/steps
            if i:
                for _ in range(steps-1):
                    start=edge(start,distance)
            dst='q'+str(side*count+i)
            if i+1==count:
                edge(start,distance,dst)
            else:
                start=edge(start,distance)
                edge(start,TAP,dst,'M5')
    return tree


# Numeric assumptions are restated in docs/shared_route.md. The Git blob
# identities pin the source of the abstract dimensions and sheet RC.
FILES = {
    'lef/NangateOpenCellLibrary.tech.lef':'db9ccc17e72a9f574264928dce8c89eda6c79f98',
    'lef/fakeram45_1024x32.lef':'8fdfec4ddcb4965522968eff61a043bb4412ed06',
    'lef/fakeram45_128x256.lef':'7a2c2ffb3e59c3bb38cee1514368566f2b021f3c',
    'lef/fakeram45_256x16.lef':'1b008ca8ae48a2410ec221d2dd692351fe49a50e',
    'setRC.tcl':'5df1dbaea2dfa466e6e638be6153b4365d1a66c0',
    'make_tracks.tcl':'0411a74b728031740c943d88d5ad9b543f98d75d',
}


def inspect(tree,fan):
    """Raw geometry is a point-to-point tree; taps use a distinct metal layer."""
    todo=['root']
    x={'root':0}
    segments=[]
    leaves=set()
    while todo:
        parent=todo.pop()
        for i,edge in enumerate(tree[parent]):
            name=edge['dst']
            if name in x or edge['length_um']<=0:
                raise ValueError('duplicate terminal, cycle or bad length')
            sign=(1 if i==0 else -1) if parent=='root' else (1 if x[parent]>0 else -1)
            x[name]=x[parent]+sign*edge['length_um']
            layer='M5' if name.startswith('q') and edge['length_um']==TAP else 'M7'
            r,c=RC[layer]
            if edge['r_ohm']!=r*edge['length_um'] or edge['c_ff']!=c*edge['length_um']:
                raise ValueError('RC inconsistent with metal and length')
            segments.append((parent,name,layer,x[parent],x[name]))
            if name.startswith('q'):
                leaves.add(name)
            elif name in tree:
                todo.append(name)
            else:
                raise ValueError('dangling terminal')
    if leaves!={'q'+str(i) for i in range(fan)} or set(tree)!=set(x)-leaves:
        raise ValueError('disconnected tree or incorrect fanout')
    for name in leaves:
        idx=int(name[1:])
        side,ordinal=divmod(idx,max(1,fan//2))
        pos=abs(x[name])-COLUMN*(1+side)-CLUSTER*ordinal
        if (x[name]<0)!=bool(side) or abs(pos-40-(TAP if ordinal+1<fan//2 else 0))>1e-6:
            raise ValueError('receiver outside allocated column')
    return segments


def channels(blocked_percent=20, *, height_um=HEIGHT):
    """Reserve power tracks and three horizontal obstructions across M7."""
    if type(blocked_percent) is not int or not 0<=blocked_percent<=100:
        raise ValueError('bad percentage')
    if not isfinite(height_um) or not HEIGHT<=height_um<=3000:
        raise ValueError('unsupported additional channel height')
    result=[]
    for t in range(ceil(height_um/PITCH)):
        y=OFFSET+PITCH*t
        if y<10 or y>height_um-10:
            continue
        if (t*blocked_percent)%100<blocked_percent:
            continue
        if any(y0-.4<=y<=y0+8.4 for y0 in (256,700,1096)):
            continue
        result.append(t)
    return result


def allocate(bits=BITS,blocked_percent=20, *, height_um=HEIGHT):
    free=channels(blocked_percent,height_um=height_um)
    if type(bits) is not int or not 1<=bits<=len(free):
        raise ValueError(f'M7 overflow: need {bits}, available {len(free)}')
    # Spread lanes evenly to avoid a tall unpopulated band at either edge.
    return [free[(2*i+1)*len(free)//(2*bits)] for i in range(bits)]


def macros(n,fan):
    """Hard footprints in micrometres, translated to each group's local origin."""
    if n not in (1,2,4,8) or fan not in (1,n):
        raise ValueError('invalid block placement')
    shapes=[]
    for col,count in enumerate((12,12,8)):
        x=-352+col*COLUMN+12
        shapes.extend((x,28+112*r,152.19,107.8) for r in range(count))
        if col==2:
            shapes.append((x,28+8*112,151.81,223.9))
    for i in range(fan):
        side,index=divmod(i,max(1,fan//2))
        origin=COLUMN+CLUSTER*index if not side else -352-CLUSTER*index
        for offset in (88,344):
            x=origin+offset if not side else origin-offset-152.19
            shapes.extend((x,28+112*r,152.19,107.8) for r in range(12))
        # Scale banks fill the horizontal space between the main SRAM columns.
        x=origin+241 if not side else origin-241-40.6
        shapes.extend((x,28+88*r,40.6,77.71) for r in range(4))
    return shapes


def check_placement(n,fan,segments,buffer):
    """Reserve vertical stripes for buffer banks, mux/DFFs and hard macros."""
    left=-(352+(fan//2)*CLUSTER)
    right=COLUMN+max(1,fan//2)*CLUSTER
    shapes=macros(n,fan)
    min_ratio=1.
    for _,dst,metal,_,x in segments:
        if dst.startswith('b'):
            w,area=22,AREA[buffer]
            begin=(x-w if x>0 else x) if abs(x)!=COLUMN else x-w/2
        else:
            w,area=12,6.384
            begin=x-w/2
        ratio=BITS*area/(w*(HEIGHT-20))
        if ratio>.60:
            raise ValueError('station over 60 percent utilization')
        min_ratio=min(min_ratio,1-ratio)
        shapes.append((begin,10,w,HEIGHT-20))
    for i,(x,y,w,h) in enumerate(shapes):
        if not (left<=x and y>=0 and x+w<=right and y+h<=HEIGHT):
            raise ValueError('off die')
        for u,v,s,t in shapes[:i]:
            if x+w>u and u+s>x and y+h>v and v+t>y:
                raise ValueError(f'overlap {x,y,w,h} {u,v,s,t}')
    return round(1-min_ratio,6)


def assign(n,mode,*,buffer='BUF_X8',spacing_um=320,tracks=None,write=None):
    """Audit all signal/track intervals, not just the aggregate cross section."""
    from collections import defaultdict
    from hashlib import sha256
    tree=topology(n,mode,spacing_um=spacing_um,buffer=buffer)
    fan=n if mode=='shared' else 1
    copies=n//fan
    segments=inspect(tree,fan)
    density=check_placement(n,fan,segments,buffer)
    if tracks is None:
        tracks=allocate()
    free=set(channels())
    if len(tracks)!=BITS or not set(tracks)<=free:
        raise ValueError('off-grid, blocked track or missing bit')
    routed=defaultdict(list)
    lengths={'M7':0.,'M5':0.}
    checksum=sha256()
    for copy in range(copies):
        shift=(1+fan)*CLUSTER*copy+352+fan//2*CLUSTER
        for bit,track in enumerate(tracks):
            tap=round(track*PITCH/.28)
            for src,dst,metal,x,y in segments:
                pos=track if metal=='M7' else tap
                a,b=sorted((shift+x,shift+y))
                routed[metal,pos].append((a,b))
                lengths[metal]+=b-a
                text=f'{copy},{bit},{src},{dst},{metal},{pos},{shift+x:.3f},{shift+y:.3f}\n'
                checksum.update(text.encode())
                if write is not None:
                    write.write(text)
    for lane in routed.values():
        lane.sort()
        if any(x[1]>y[0]+1e-8 for x,y in zip(lane,lane[1:])):
            raise ValueError('overlapping metal intervals')
    worst={'root':0.}
    for src,dst,_,x,y in segments:
        worst[dst]=worst[src]+abs(y-x)
    return dict(n=n,mode=mode,receivers=n*BITS,trees=copies*BITS,
                buffers=copies*BITS*(len(tree)-1),buffer=buffer,
                buffer_area_um2=round(copies*BITS*(len(tree)-1)*AREA[buffer],3),
                station_peak_utilization=density,spacing_um=spacing_um,
                floorplan_width_um=(copies+n)*CLUSTER,height_um=HEIGHT,
                footprint_mm2=(copies+n)*CLUSTER*HEIGHT/1e6,macro_count=33*copies+28*n,
                segments=copies*BITS*len(segments),assignment_sha256=checksum.hexdigest(),
                length_mm={k:round(v/1e3,6) for k,v in lengths.items()},
                max_path_um=round(max(worst.values()),3),
                wire_cap_pf=round(sum(RC[k][1]*v/1e3 for k,v in lengths.items()),6),
                per_source_bit=tree)


def guardband():
    """Re-open the height for a conservative 25% track reservation.

    Keep the 10 um edge margins and the y-coordinates of each interior
    obstacle fixed. Search at the 1.4 um Nangate45 row pitch, then show
    the next round-number envelope. No change to the electrical topology.
    """
    target=ceil(BITS*100/95)
    def capacity(h):
        return len(channels(25,height_um=h))
    minimum=next(i*1.4 for i in range(1000,1201) if capacity(i*1.4)>=target)
    height=1520
    available=capacity(height)
    extra=(height-HEIGHT)*CLUSTER/1e6
    if len(set(allocate(blocked_percent=25,height_um=height)))!=BITS or available<target:
        raise ValueError('insufficient routing reserve')
    return dict(height_um=height,min_row_multiple_height_um=round(minimum,3),
                blocked_pct=25,target_free_fraction=.05,required=BITS,
                available=available,free_tracks=available-BITS,
                free_fraction=1-BITS/available,extra_fraction=height/HEIGHT-1,
                shared=[dict(n=n,added_envelope_mm2=round((n+1)*extra,6),
                             envelope_mm2=(n+1)*CLUSTER*height/1e6,
                             saving_vs_1400_private=1-(n+1)*height/(2*n*HEIGHT))
                        for n in (2,4,8)],
                capacity_only=True)


def report(folder=None):
    from hashlib import sha256
    from pathlib import Path
    cases=[]
    for n in (1,2,4,8):
        for mode in ('private','shared'):
            if folder:
                folder.mkdir(parents=True,exist_ok=True)
                path=folder/f'{mode}{n}.csv'
                with path.open('w',encoding='ascii',newline='') as f:
                    cases.append(assign(n,mode,write=f))
                if sha256(path.read_bytes()).hexdigest()!=cases[-1]['assignment_sha256']:
                    raise ValueError('missing or stale route export')
            else:
                cases.append(assign(n,mode))
    sensitivity=[]
    for percent in (0,10,20,25,30):
        free=len(channels(percent))
        sensitivity.append(dict(blocked_pct=percent,available=free,required=BITS,
                                margin=free-BITS,feasible=free>=BITS))
    return dict(method='abstract dedicated parallel corridors at block pins',
                source_sha256=sha256(Path(__file__).read_bytes()).hexdigest(),
                inputs=FILES,rc_per_um_ohm_ff=RC,
                horizontal_layer='M7',pitch_um=PITCH,offset_um=OFFSET,
                station_target_density=.60,capacity=sensitivity,
                geometry=dict(cluster_um=[528,1400],activation_um=[528,1400],
                              power_reserve_pct=20,keepouts_y_um=[[256,264],[700,708],[1096,1104]],
                              edge_guard_um=10,data_bits=1024,scale_bits=256),
                default_utilization=BITS/len(channels()),guardband=guardband(),
                cases=cases,detailed_route=False,signoff=False,
                excludes=['via stacks and endpoint escape','clock and ready trees',
                          'macro-pin to abstract block port','inter-layer coupling',
                          'standard-cell placement and complete PDN','DRC and silicon calibration'])


if __name__=='__main__':
    from argparse import ArgumentParser
    from pathlib import Path
    import json
    p=ArgumentParser(description=__doc__)
    p.add_argument('--export',type=Path,help='optional per-interval track CSV directory')
    args=p.parse_args()
    data=report(args.export)
    out=Path(__file__).resolve().parents[1]/'results/shared_route.json'
    out.write_text(json.dumps(data,indent=2,allow_nan=False)+'\n')
    print('M7 channels',len(channels()),'required',BITS)
    for r in data['cases']:
        print(r['mode'],r['n'],r['segments'],r['length_mm'],r['wire_cap_pf'],'pF',r['buffers'],'buffers')
