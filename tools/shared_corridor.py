"""Allocate all 1,280 inter-block nets at the smallest guarded row multiple."""
from collections import defaultdict
from hashlib import sha256
from pathlib import Path
import argparse
import math
from .shared_common import OUT, BUILD, digest, write
from .shared_route import BITS, COLUMN, PITCH, OFFSET, CLUSTER, HEIGHT, channels, allocate, inspect, assign


def minimum_height(reserve=25, spare=.05):
    if not 0<=spare<1:
        raise ValueError('invalid margin')
    for rows in range(1000,2100):
        height=rows*14/10
        if len(channels(reserve,height_um=height))*(1-spare)>=BITS:
            return height
    raise ValueError('track margin unavailable')


def layout(n,buf,spacing,height,tracks,reserve,folder=None):
    """Reuse original horizontal geometry with taller cell stations and pin rows."""
    if height<HEIGHT or not math.isclose(height/1.4,round(height/1.4)):
        raise ValueError('height is not an integer number of rows')
    logical=assign(n,'shared',buffer=buf,spacing_um=spacing)
    edges=inspect(logical['per_source_bit'],n)
    width=(1+n)*CLUSTER
    shift=2*COLUMN+n//2*CLUSTER
    free=set(channels(reserve,height_um=height))
    if len(tracks)!=BITS or len(set(tracks))!=BITS or not set(tracks)<=free:
        raise ValueError('illegal route')
    # A macro block position is unchanged. Receiving banks can use the
    # taller stripes; pin escapes on the internal layers are not assigned.
    intervals=defaultdict(list)
    output=bytearray(b'bit,source,destination,metal,track,x_start_um,x_end_um,y_um\n')
    largest=0.
    for bit,t in enumerate(tracks):
        for src,dst,metal,x0,x1 in edges:
            y=OFFSET+t*PITCH
            if metal=='M7':
                lane=t
            else:
                lane=round((y-OFFSET)/.28)
                tap_y=OFFSET+lane*.28
                largest=max(largest,abs(tap_y-y))
                y=tap_y
            a,b=sorted((shift+x0,shift+x1))
            if a<0 or b>width or a==b or not 9.8<=y<=height-9.8:
                raise ValueError('segment outside corridor')
            intervals[metal,lane].append((a,b,bit))
            output.extend(f'{bit},{src},{dst},{metal},{lane},{x0+shift:.3f},{x1+shift:.3f},{y:.3f}\n'.encode())
    for lane in intervals.values():
        lane.sort()
        for left,right in zip(lane,lane[1:]):
            if left[1]>right[0]+1e-8 or left[2]!=right[2]:
                raise ValueError('short or collinear overlap')
    h=sha256(output).hexdigest()
    if folder is not None:
        folder.mkdir(parents=True,exist_ok=True)
        target=folder/f'group{n}_{buf}_{spacing}.csv'
        target.write_bytes(output)
        if digest(target)!=h:
            raise RuntimeError('incomplete route export')
    return dict(n=n,buffer=buf,spacing_um=spacing,segments=len(edges)*BITS,
                receivers=n*BITS,sha256=h,wire_cap_pF=logical['wire_cap_pf'],
                area_envelope_mm2=width*height/1e6,largest_tap_offset_um=round(largest,5),
                versus_private_1400_saving=1-(n+1)*height/(2*n*HEIGHT))


def report(folder=None):
    h=minimum_height()
    t=allocate(BITS,25,height_um=h)
    return dict(height_um=h,reserve_pct=25,available=len(channels(25,height_um=h)),
                bits=BITS,source_sha256=digest(Path(__file__)),routes=[
                    layout(n,b,s,h,t,25,folder) for n,b,s in
                    [(2,'BUF_X1',320),(4,'BUF_X2',320),(8,'BUF_X2',320),
                     (8,'BUF_X4',528),(8,'BUF_X8',528)]],
                includes_pin_escapes=False,includes_vias=False)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--folder',type=Path,default=BUILD/'physical/guarded')
    r=report(parser.parse_args().folder)
    write(OUT/'shared_corridor.json',r)
    print(r['height_um'],r['available'],r['routes'][3])
