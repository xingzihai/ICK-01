"""Nangate45 branch slice with explicit pin access, routing and wire RC."""
from collections import Counter,defaultdict
from dataclasses import dataclass
from pathlib import Path
from functools import lru_cache
import argparse
import json
import os
import re
import subprocess

from .shared_common import ROOT,digest,write
from .shared_control import LIB
from .array_map import LIB_SHA

BUILD=ROOT/'build/physical07'
TECH='NangateOpenCellLibrary.tech.lef'
CELL='NangateOpenCellLibrary.macro.mod.lef'
FILES={TECH:'834a79295054cd4209178d1bade67c353863c47bb4b3c22ee38b862b7cec37f2',
       CELL:'a43aea339f12a57a63497783e508ba16f3da2dc056d3247dec7d99707c2dedef'}
ROOTS=ROOT/'results'
BITS=16
# All internal coordinates use nm. DEF uses 2000 units/micron.
PITCH=190
ROW=1400
HEIGHT=13*ROW
WIDTH=PITCH*20100
SITE='FreePDK45_38x28_10R_NP_162NW_34O'
M7=[1,2,3,5,6,7,9,10,11,13,14,15,17,18,19,21]
# Ohms, fF per um. Platform setRC.tcl uses kohm and fF.
RC={1:(5.4286,.0741819),2:(3.57167,.0833611),3:(3.57147,.103981),
    4:(1.50001,.119150),5:(1.5,.109256),6:(1.5,.114168),7:(.187501,.117491)}
VIA_NAMES={1:'via1_4',2:'via2_4',3:'via3_1',4:'via4_0',5:'via5_0',6:'via6_0'}
ACCESS={'BUF_X4':dict(A=95,Z=1045),'BUF_X1':dict(A=95,Z=475),
        'AND2_X4':dict(A1=285,A2=95,ZN=1425),
        'DFF_X1':dict(D=855,CK=1615,Q=3135),
        'OR4_X1':dict(A1=95,A2=285,A3=475,A4=665,ZN=1045)}
NODES=dict(b0=-216,b1=-744,b2=-1272,b3=176,b4=392,b5=920,b6=1448,
           q0=-228.04,q1=-756.04,q2=-1284.04,q3=-1800,
           q4=404.04,q5=932.04,q6=1460.04,q7=1976)
DEST={'a':['b0','b3'],'b0':['q0','b1'],'b1':['q1','b2'],'b2':['q2','q3'],
      'b3':['b4'],'b4':['q4','b5'],'b5':['q5','b6'],'b6':['q6','q7']}
CENTER=1820000
def pos(key,shift=0):
    return round((CENTER+1000*NODES[key])/PITCH)*PITCH+shift


def nm(value):
    return round(float(value)*1000)


def parse_lef(path):
    src=(path/TECH).read_text()
    layers={}
    for m in re.finditer(r'(?ms)^LAYER ((?:metal|via)\d+)\n(.*?)^END \1$',src):
        name,body=m.groups()
        num=int(re.search(r'\d+',name)[0])*(1 if name.startswith('metal') else -1)
        w=nm(re.search(r'\bWIDTH\s+([.\d]+)\s*;',body)[1])
        sp=nm(re.search(r'\b(?:SPACING\s+|WIDTH 0\.0000\s+)([.\d]+)',body)[1])
        r=float(re.search(r'\bRESISTANCE (?:RPERSQ )?([.\d]+)',body)[1])
        layers[num]=w,sp,r

    def rectangles(body):
        pattern=r'LAYER ((?:metal|via)\d+) ;|RECT ([-.\d ]+) ;'
        for match in re.finditer(pattern,body):
            name,values=match.groups()
            if name:
                layer=int(re.search(r'\d+',name)[0])*(1 if name.startswith('metal') else -1)
            else:
                yield layer,tuple(nm(v) for v in values.split())

    vias={m[1]:dict(rectangles(m[2])) for m in re.finditer(
        r'(?ms)^VIA (via\d+_\d+) DEFAULT\n(.*?)^END \1$',src)}
    macros={}
    src=(path/CELL).read_text()
    for cell in ACCESS:
        body=src.split('MACRO '+cell+'\n')[1].split('END '+cell+'\n')[0]
        w,h=map(nm,re.search(r'SIZE ([.\d]+) BY ([.\d]+)',body).groups())
        if h!=ROW or w%PITCH: raise ValueError('bad site alignment')
        pins={m[1]:list(rectangles(m[2])) for m in re.finditer(r'(?ms)^  PIN (\w+)\n(.*?)^  END \1$',body)}
        pins['OBS']=list(rectangles(body.split('  OBS')[1]))
        macros[cell]=w,pins
    return layers,vias,macros


@dataclass(frozen=True)
class Shape:
    layer:int
    rect:tuple
    net:str
    source:str


def gap(a,b):
    return max(0,a[0]-b[2],b[0]-a[2]),max(0,a[1]-b[3],b[1]-a[3])


def overlap(a,b):
    return min(a[2],b[2])>max(a[0],b[0]) and min(a[3],b[3])>max(a[1],b[1])


class Layout:
    def __init__(self,path):
        self.layers,self.vias,self.macros=parse_lef(path)
        self.shapes=[]
        self.cells={}
        self.ports={}
        self.netpins=defaultdict(dict)
        self.edges=defaultdict(list)
        self.routes=defaultdict(list)
        self.pins=defaultdict(list)
        self.pin_hits=set()

    def rectangle(self,l,box,net,kind):
        if any(x%5 for x in box) or box[0]>=box[2] or box[1]>=box[3]:
            raise ValueError(('invalid geometry',box))
        self.shapes.append(Shape(l,box,net,kind))

    def inst(self,name,kind,x,row,pins,mirror=False):
        w,pins_lef=self.macros[kind]
        flip=bool(row%2)
        orient=('N','FN','FS','S')[mirror+2*flip]
        if x%PITCH or name in self.cells or x<0 or x+w>WIDTH or not 0<=row<13:
            raise ValueError('bad instance')
        self.cells[name]=(kind,x,row,orient,pins)
        y=row*ROW
        for p,pieces in pins_lef.items():
            net=pins.get(p,p if p in ('VDD','VSS') else name+':'+p)
            for layer,(a,b,c,d) in pieces:
                if mirror: a,c=w-c,w-a
                if flip: b,d=ROW-d,ROW-b
                box=(x+a,y+b,x+c,y+d)
                self.rectangle(layer,box,net,'cell:'+name)
                self.pins[name,p].append(box)
        for p,net in pins.items():
            dx=ACCESS[kind][p]
            dy=490 if kind=="AND2_X4" and p=="A1" else 630
            a=(1,x+(w-dx if mirror else dx),y+(ROW-dy if flip else dy))
            self.netpins[net][name+':'+p]=a
            self.via(net,a,'via1_8' if kind=='AND2_X4' and p=='ZN' else 'via1_4',(name,p))

    def port(self,net,t,direction):
        l,x,y=t
        w=self.layers[l][0]//2
        self.ports[net]=(direction,t)
        self.netpins[net][net]=t
        self.rectangle(l,(x-w,y-w,x+w,y+w),net,'port')

    def via(self,net,t,name=None,pin=None):
        l,x,y=t
        name=name or VIA_NAMES[l]
        boxes=self.vias[name]
        if set(boxes)!={l,l+1,-l}: raise ValueError(name)
        for layer,(a,b,c,d) in boxes.items():
            box=x+a,y+b,x+c,y+d
            self.rectangle(layer,box,net,'via')
            if layer==1 and pin:
                if not any(overlap(box,p) for p in self.pins[pin]):
                    raise ValueError(('pin miss',pin,box))
                self.pin_hits.add(pin)
        target=(l+1,x,y)
        self.edges[net].append((t,target,self.layers[-l][2],0.,name))
        self.routes[net].append(f'metal{l} ( {2*x} {2*y} ) {name}')
        return target

    def line(self,net,a,b):
        if a==b: return
        l,x,y=a
        m,z,v=b
        if l!=m or (x!=z and y!=v): raise ValueError((a,b))
        w=self.layers[l][0]//2
        box=min(x,z)-w,min(y,v)-w,max(x,z)+w,max(y,v)+w
        self.rectangle(l,box,net,'wire')
        length=(abs(x-z)+abs(y-v))/1000
        r,c=RC[l]
        self.edges[net].append((a,b,length*r,length*c,'metal'+str(l)))
        self.routes[net].append(f'metal{l} ( {x*2} {y*2} ) ( {z*2} {v*2} )')

    def rowbus(self,net,ls):
        ls=sorted(set(ls))
        for a,b in zip(ls,ls[1:]): self.line(net,a,b)

    def up(self,net,t,target):
        while t[0]<target: t=self.via(net,t)
        return t

    def access(self,net,pin,layer=2):
        _,x,y=self.netpins[net][pin]
        return self.up(net,(2,x,y),layer)

    def assemble(self,ys=None,flip=False):
        for i,track in enumerate(M7):
            y=70+track*800 if ys is None else ys[i]
            row=y//ROW
            shift=i%2*24*PITCH
            suffix=f'_{i}'
            self.port('a'+suffix,(7,CENTER,y),'INPUT')
            for key,dest in DEST.items():
                for node in dest:
                    gate=node in ('b0','b3')
                    kind='AND2_X4' if gate else 'BUF_X1' if node[0]=='q' else 'BUF_X4'
                    pins=(dict(A1=key+suffix,A2='en'+str(int(node=='b3')),ZN=node+suffix)
                          if gate else dict(A=key+suffix,Z=node+suffix))
                    self.inst('u_'+node+suffix,kind,pos(node,shift),row,pins,NODES[node]<0)
            for key in DEST:
                net=key+suffix
                nodes=[]
                for pin,t in self.netpins[net].items():
                    if t[0]==7: nodes.append(t)
                    else:
                        a=self.access(net,pin)
                        p=(2,a[1],y)
                        self.line(net,a,p)
                        nodes.append(self.up(net,p,7))
                self.rowbus(net,nodes)
            for k in range(8):
                net=f'q{k}_{i}'
                self.port(net,self.access(net,'u_'+net+':Z'),'OUTPUT')
        clock_y=next(y for y in (range(17850,16990,-280) if flip else range(17990,16990,-280))
                     if all(abs(y-a)>280 for a in (ys or [16780])))
        enable_y=next(y for y in (17430,17850,17150,17990)
                      if all(abs(y-a)>180 for a in (ys or [16780])))
        clocks=[]
        for k,key in enumerate(('b0','b3')):
            x=pos(key)-36*PITCH
            y=12*ROW+630
            mask={f'A{j+1}':f'mask_{4*k+j}' for j in range(4)}
            d,q,en=f'd{k}',f'r{k}',f'en{k}'
            self.inst('or'+str(k),'OR4_X1',x,12,dict(mask,ZN=d))
            self.inst('ff'+str(k),'DFF_X1',x+9*PITCH,12,dict(D=d,Q=q,CK='clk'))
            self.inst('ctl'+str(k),'BUF_X4',x+29*PITCH,12,dict(A=q,Z=en))
            for pin,net in mask.items():
                a=self.access(net,f'or{k}:'+pin)
                p=(2,a[1],HEIGHT-140)
                self.line(net,a,p)
                self.port(net,p,'INPUT')
            for net in (d,q):
                self.rowbus(net,[self.access(net,p,3) for p in self.netpins[net]])
            ck=self.access('clk',f'ff{k}:CK')
            tap=2,ck[1],clock_y
            self.line('clk',ck,tap)
            clocks.append(self.up('clk',tap,5))
            branch=defaultdict(list)
            for pin in self.netpins[en]:
                if pin.endswith(':A2'):
                    a=self.access(en,pin)
                    branch[a[1]].append(a)
            a=self.access(en,f'ctl{k}:Z')
            first=(2,a[1],enable_y)
            self.line(en,a,first)
            trunk=[self.via(en,first)]
            for xx,taps in branch.items():
                point=(2,xx,enable_y)
                self.rowbus(en,taps+[point])
                trunk.append(self.via(en,point))
            self.rowbus(en,trunk)
        c=(5,CENTER,clock_y)
        self.port('clk',c,'INPUT')
        self.rowbus('clk',clocks+[c])
        for row in range(14):
            y=row*ROW
            net='VDD' if row%2 else 'VSS'
            self.rectangle(1,(0,y-85,WIDTH,y+85),net,'rail')
        return self


def audit(d):
    rows=defaultdict(list)
    for key,(kind,x,r,ori,pins) in d.cells.items():
        rows[r].append((x,x+d.macros[kind][0]))
        if ori not in (('FS','S') if r%2 else ('N','FN')): raise ValueError('bad rail polarity')
        for pin in pins:
            if (key,pin) not in d.pin_hits: raise ValueError('no pin access')
    for row in rows.values():
        row.sort()
        if any(a[1]>b[0] for a,b in zip(row,row[1:])): raise ValueError('cell overlap')
    # Per-layer x sweep. Only minimum-width tracks and official via plates.
    layers=defaultdict(list)
    for item in d.shapes: layers[item.layer].append(item)
    bad=[]
    pairs=0
    for l,items in layers.items():
        w,sp,_=d.layers[l]
        active=[]
        for s in sorted(items,key=lambda o:o.rect[0]):
            if s.source=='wire' and min(s.rect[2]-s.rect[0],s.rect[3]-s.rect[1])!=w:
                raise ValueError('unexpected wire width')
            active=[b for b in active if b.rect[2]+sp>s.rect[0]]
            for b in active:
                if (s.source==b.source and s.source.startswith('cell:')) or (l>0 and s.net==b.net): continue
                dx,dy=gap(s.rect,b.rect)
                pairs+=1
                if dx*dx+dy*dy<sp*sp: bad.append((s,b,(dx,dy)))
            active.append(s)
    if bad: raise ValueError((len(bad),bad[:4]))
    # Check a rooted connected tree with no electrically floating shapes.
    for net,pins in d.netpins.items():
        adj=defaultdict(set)
        for a,b,*_ in d.edges[net]:
            adj[a].add(b)
            adj[b].add(a)
        seen=set()
        stack=[next(iter(pins.values()))]
        while stack:
            p=stack.pop()
            seen.add(p)
            stack.extend(adj[p]-seen)
        if not set(pins.values())<=seen or len(seen)!=len(d.edges[net])+1:
            raise ValueError(('open or cycle',net))
    return dict(instances=len(d.cells),nets=len(d.netpins),accesses=len(d.pin_hits),
                shapes=len(d.shapes),spacing_comparisons=pairs,min_spacing_violations=0,
                opens=0,shorts=0,placement_overlaps=0)


def power(d):
    # Vertical M4 tap pair beside each station, with external grid access on M4.
    d.rails=defaultdict(list)
    for r in range(14):
        net='VDD' if r%2 else 'VSS'
        y=r*ROW*2
        d.rails[net].append(f'metal1 340 ( 0 {y} 0 ) ( {WIDTH*2} {y} 0 )')
    stations=[pos(k)+7300 for k in NODES]+[pos(k)-11100 for k in ('b0','b3')]
    for station in stations:
        for k,net in enumerate(('VDD','VSS')):
            x=95+280*(round((station-95)/280)+k*2)
            d.rectangle(4,(x-70,0,x+70,HEIGHT),net,'wire')
            d.rails[net].append(f'metal4 280 ( {2*x} 0 0 ) ( {2*x} {2*HEIGHT} 0 )')
            for r in range(1-k,14,2):
                y=r*ROW
                for l in (1,2,3):
                    name=VIA_NAMES[l]
                    for layer,(a,b,c,e) in d.vias[name].items():
                        d.rectangle(layer,(x+a,y+b,x+c,y+e),net,'via')
                    d.rails[net].append(f'metal{l} {2*d.layers[l][0]} ( {2*x} {2*y} ) {name}')
    for cell in d.cells:
        for k,net in enumerate(('VDD','VSS')):
            if not any(overlap(s.rect,p) for s in d.shapes if s.source=='rail' and s.net==net
                       for p in d.pins[cell,net]):
                raise ValueError(('unpowered',cell,net))
    return len(stations)


def definition(d):
    lines=['VERSION 5.8 ;','DIVIDERCHAR "/" ;','BUSBITCHARS "[]" ;','DESIGN slice07 ;',
           'UNITS DISTANCE MICRONS 2000 ;',f'DIEAREA ( 0 -170 ) ( {2*WIDTH} {2*HEIGHT+170} ) ;']
    for r in range(13):
        orientation='FS' if r%2 else 'N'
        lines.append(f'ROW ROW_{r} {SITE} 0 {r*ROW*2} {orientation} DO {WIDTH//PITCH} BY 1 STEP 380 0 ;')
    for i in range(1,11):
        pitch_x=190 if i<=3 else 280 if i<=6 else 800 if i<=8 else 1600
        pitch_y=140 if i<=3 else pitch_x
        lines.extend([f'TRACKS X 190 DO {(WIDTH-95)//pitch_x+1} STEP {2*pitch_x} LAYER metal{i} ;',
                      f'TRACKS Y 140 DO {(HEIGHT-70)//pitch_y+1} STEP {2*pitch_y} LAYER metal{i} ;'])
    lines.append(f'COMPONENTS {len(d.cells)} ;')
    for key,(kind,x,r,ori,_) in d.cells.items():
        lines.append(f'- {key} {kind} + FIXED ( {2*x} {2*r*ROW} ) {ori} ;')
    lines.extend(['END COMPONENTS',f'PINS {len(d.ports)} ;'])
    for pin,(direction,(l,x,y)) in d.ports.items():
        w=d.layers[l][0]
        lines.extend([f'- {pin} + NET {pin} + DIRECTION {direction} + USE SIGNAL',
                      f'  + LAYER metal{l} ( {-w} {-w} ) ( {w} {w} ) + FIXED ( {2*x} {2*y} ) N ;'])
    lines.extend(['END PINS','SPECIALNETS 2 ;'])
    for net in ('VDD','VSS'):
        role='POWER' if net=='VDD' else 'GROUND'
        lines.append(f'- {net} ( * {net} ) + USE {role}')
        lines.append('  + ROUTED '+'\n    NEW '.join(d.rails[net])+' ;')
    lines.extend(['END SPECIALNETS',f'NETS {len(d.netpins)} ;'])
    for net,pins in d.netpins.items():
        def pin(p):
            return p.replace(':',' ') if ':' in p else 'PIN '+p
        lines.append('- '+net+' '+ ' '.join('( '+pin(p)+' )' for p in pins))
        lines.append('  + ROUTED '+'\n    NEW '.join(d.routes[net])+' ;')
    return '\n'.join(lines+['END NETS','END DESIGN'])+'\n'


def verilog(d):
    lines=['module slice07('+', '.join(d.ports)+');']
    lines.extend(f'  {direction.lower()} {p};' for p,(direction,_) in d.ports.items())
    lines.extend(f'  wire {net};' for net in d.netpins if net not in d.ports)
    for key,(kind,x,r,ori,pins) in d.cells.items():
        conn=', '.join(f'.{p}({n})' for p,n in pins.items())
        lines.append(f'  {kind} {key} ({conn});')
    return '\n'.join(lines+['endmodule'])+'\n'


def spef(d,factor):
    lines=['*SPEF "IEEE 1481-1998"','*DESIGN "slice07"','*DATE "2026-12-20"',
           '*VENDOR "ick"','*PROGRAM "physical07"','*VERSION "1"','*DESIGN_FLOW "PIN_CAP NONE"',
           '*DIVIDER /','*DELIMITER :','*BUS_DELIMITER [ ]','*T_UNIT 1 NS','*C_UNIT 1 FF',
           '*R_UNIT 1 OHM','*L_UNIT 1 HENRY','*PORTS']
    lines.extend(f'{p} {direction[0]}' for p,(direction,_) in d.ports.items())
    for net,pins in d.netpins.items():
        nodes={t:p for p,t in pins.items()}
        if len(nodes)!=len(pins): raise ValueError('co-located terminals')
        ctot=sum(c for _,_,_,c,_ in d.edges[net])*factor
        lines.extend([f'*D_NET {net} {ctot:.10f}','*CONN'])
        for pin in pins:
            if pin in d.ports: lines.append(f'*P {pin} {d.ports[pin][0][0]}')
            else:
                role='O' if pin.split(':')[1] in ('Z','ZN','Q') else 'I'
                lines.append(f'*I {pin} {role}')
        caps=defaultdict(float)
        res=[]
        for a,b,r,c,name in d.edges[net]:
            for p in (a,b):
                nodes.setdefault(p,net+':'+str(len(nodes)+1))
                caps[nodes[p]]+=c*factor/2
            res.append((nodes[a],nodes[b],r*factor))
        lines.append('*CAP')
        lines.extend(f'{i} {p} {c:.10f}' for i,(p,c) in enumerate(caps.items(),1) if c)
        lines.append('*RES')
        lines.extend(f'{i} {a} {b} {r:.10f}' for i,(a,b,r) in enumerate(res,1))
        lines.append('*END')
    return '\n'.join(lines)+'\n'


def seam(d,upper,flip):
    # Return only geometry that could interact across an abutment.
    planes=defaultdict(list)
    for s in d.shapes:
        l=s.layer
        a,b,c,e=s.rect
        if upper != flip: b,e=b-HEIGHT,e-HEIGHT
        if flip: b,e=-e,-b
        if b<=400 and e>=-400:
            planes[l].append((s.net,(a,b,c,e)))
    return planes


def abut(upper,lower,layers):
    checks=merged=0
    for l,items in upper.items():
        for net,a in items:
            for other,b in lower.get(l,[]):
                if net==other and net in ('VDD','VSS'):
                    if l<0:
                        if a==b:
                            merged+=1
                            continue
                    else: continue
                dx,dy=gap(a,b)
                checks+=1
                if dx*dx+dy*dy<layers[l][1]**2:
                    raise ValueError(('tile collision',net,a,other,b,l))
    return checks,merged


def tile(path,lib=None):
    # 10 um end keepouts. Every fourth M7 track plus three obstacles reserved.
    free=[70+i*800 for i in range(1900) if i%4 and
          10000<=70+i*800<=1510000 and
          all(not p-400<=70+i*800<=p+8400 for p in (256000,700000,1096000))]
    y=11200
    pattern={}
    seams={}
    used=set()
    gaps=[]
    checks=merged=0
    previous=None
    plan=[]
    corners=defaultdict(list)
    if lib is not None: (BUILD/'variants').mkdir(exist_ok=True)
    for i in range(80):
        start=y
        while y+HEIGHT<=1510000:
            tracks=[p-y for p in free if y+320<=p<=y+HEIGHT-320]
            if len(tracks)>=16: break
            y+=ROW
        else: raise ValueError('M7 height overflow')
        flip=bool((y//ROW)%2)
        tracks=tracks[:16]
        used.update((y+p-70)//800 for p in tracks)
        local=tuple(HEIGHT-p for p in reversed(tracks)) if flip else tuple(tracks)
        key=(local,flip)
        if key not in pattern:
            d=Layout(path).assemble(local,flip)
            power(d)
            audit(d)
            if lib is not None:
                if verilog(d)!=(BUILD/'slice.v').read_text(): raise ValueError('variant connectivity')
                for factor in (1,2):
                    corners[factor].append(sta(d,lib,factor,f'variants/row{i}_'))
            pattern[key]=(seam(d,False,flip),seam(d,True,flip))
        if previous is not None and y==start:
            pair=(previous,key)
            if pair not in seams:
                seams[pair]=abut(pattern[previous][1],pattern[key][0],d.layers)
            n,m=seams[pair]
            checks+=n
            merged+=m
        if y!=start:
            gaps.append([start/1000,y/1000])
        plan.append([y,flip,local])
        previous=key
        y+=HEIGHT
    if len(used)!=1280: raise ValueError('duplicate tracks')
    write(BUILD/'tiles.json',plan)
    envelope=[]
    for factor,cases in corners.items():
        envelope.append(dict(rc_factor=factor,variant_checks=len(cases),
                max_data_propagation_ns=round(max(t['paths']['data']['max']['arrival_ns'] for t in cases)-.4,7),
                max_enable_arrival_ns=max(t['paths']['enable']['max']['arrival_ns'] for t in cases),
                min_setup_ns=min(r['max']['slack_ns'] for t in cases for r in t['paths'].values()),
                min_hold_ns=min(r['min']['slack_ns'] for t in cases for r in t['paths'].values()),
                cap_violations=sum(t['cap_violations'] for t in cases),
                slew_violations=sum(t['transition_violations'] for t in cases),
                max_load_error_fF=max(t['peak_load_difference_fF'] for t in cases)))
    return dict(timing=envelope,tiles=80,bits=len(used),variants=len(pattern),abutments=79-len(gaps),
                seam_checks=checks,seam_spacing_errors=0,coincident_supply_cuts_merged=merged,
                clear_bands_um=gaps,top_row_um=y/1000,channel_height_um=1520,
                available_tracks=len(free),global_track_headroom=1-len(used)/len(free),
                plan_sha256=digest(BUILD/'tiles.json'))


def check_functions(d):
    # Independent one-hot activation patterns, crossed with all 256 masks.
    # DFF_X1 represents one command capture. No reset, stall or protocol model.
    values={f'mask_{j}':sum(0xffff<<(16*i) for i in range(256) if i>>j&1)
            for j in range(8)}
    pattern=sum(1<<(16*i) for i in range(256))
    values.update({f'a_{i}':pattern<<i for i in range(BITS)})
    todo=dict(d.cells)
    while todo:
        old=len(todo)
        for name,(kind,_,_,_,pins) in list(todo.items()):
            args=[n for p,n in pins.items() if p in ('A','D','A1','A2','A3','A4')]
            if any(x not in values for x in args): continue
            data=[values[n] for n in args]
            out,=[n for p,n in pins.items() if p in ('Q','ZN','Z')]
            if out in values: raise ValueError('duplicate driver')
            if kind=='DFF_X1' and pins['CK']!='clk': raise ValueError('wrong clock')
            if kind=='AND2_X4': values[out]=data[0]&data[1]
            elif kind=='OR4_X1': values[out]=data[0]|data[1]|data[2]|data[3]
            else: values[out],=data
            del todo[name]
        if len(todo)==old: raise ValueError('combinational cycle')
    for k in range(8):
        active=sum(1<<(16*i) for i in range(256) if i & (15<<(k//4*4)))
        for bit in range(BITS):
            if values[f'q{k}_{bit}']!=active<<bit:
                raise ValueError('functional mismatch')
    return 256*BITS


def measure(d):
    lengths=Counter()
    counts=Counter()
    c=Counter()
    for net,edges in d.edges.items():
        cls='data' if net[0] in 'ab' else 'enable' if net.startswith('en') else 'other'
        for a,b,r,cap,k in edges:
            if a[0]==b[0]:
                lengths[k]+=(abs(a[1]-b[1])+abs(a[2]-b[2]))
            else: counts[k]+=1
            c[cls]+=cap
    kinds=Counter(v[0] for v in d.cells.values())
    area=sum(n*d.macros[k][0]*ROW for k,n in kinds.items())/1e6
    return dict(cell_counts=dict(kinds),cell_area_um2=area,track_width_um=WIDTH/1000,
                height_um=HEIGHT/1000,signal_wire_um={k:v/1000 for k,v in sorted(lengths.items())},
                signal_vias=dict(sorted(counts.items())),signal_via_count=sum(counts.values()),
                wire_cap_fF={k:round(v,6) for k,v in c.items()},
                data_wire_fF_per_bit=round(c['data']/BITS,6))


TCL=ROOT/'constraints/physical07.tcl'


@lru_cache(maxsize=1)
def pin_loads(lib):
    from .shared_direct_sta import liberty_capacities
    caps=liberty_capacities(lib)
    limits={}
    for cell in re.split(r'(?m)^\s*cell\s*\(',lib.read_text())[1:]:
        name=cell.split(')')[0].strip()
        if name not in ACCESS: continue
        for body in re.split(r'(?m)^\s*pin\s*\(',cell)[1:]:
            m=re.search(r'max_capacitance\s*:\s*([.\d]+)',body)
            if m: limits[name,body.split(')')[0].strip()]=float(m[1])
    return caps,limits


def sta(d,lib,factor,prefix=''):
    file=f'{prefix}slice{factor}.spef'
    (BUILD/file).write_text(spef(d,factor))
    env=dict(os.environ,ICK_LIB=str(lib),ICK_SPEF=file)
    run=subprocess.run(['sta','-no_init','-no_splash','-exit',str(TCL)],env=env,cwd=BUILD,
                       stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,timeout=60)
    log=run.stdout
    (BUILD/(file+'.log')).write_text(log)
    if (run.returncode or not log.startswith('CHECK\nPATH ') or not log.strip().endswith('DONE')
        or re.search(r'(?m)^(Warning:|Error:)',log)):
        raise ValueError('incomplete or unannotated STA '+log[:220])
    paths=defaultdict(dict)
    for block in log.split('LOADS\n')[0].split('PATH ')[1:]:
        role,mode=block.splitlines()[0].split()
        summary=block.split('SUMMARY\n')[1]
        terminals=re.findall(r'^(\S+) \(\S+\)\s+(\S+) \(\S+\)\s+([-\d.]+)$',summary,re.M)
        ends={f'ff{k}/D' for k in range(2)} if role=='mask' else set(x for x in d.ports if x.startswith('q'))
        if {p for _,p,_ in terminals}!=ends or len(terminals)!=len(ends):
            raise ValueError(('incomplete endpoints',role,mode,len(terminals)))
        for launch,end,_ in terminals:
            if role=='mask': good=int(launch.split('_')[1])//4==int(end[2])
            elif role=='enable': good=int(launch[2])==int(end[1])//4
            else: good=launch[1:]==end[2:]
            if not good: raise ValueError('wrong launch domain')
        worst=min(float(v) for _,_,v in terminals)
        arrival=float(re.search(r'([-\d.]+)\s+data arrival time',block)[1])
        if worst!=float(re.search(r'([-\d.]+)\s+slack \(',block)[1]):
            raise ValueError('timing summary mismatch')
        paths[role][mode]=dict(endpoints=len(terminals),arrival_ns=arrival,slack_ns=worst,
                               start=terminals[0][0],end=terminals[0][1])
    if len(paths)!=3 or any(set(s)!={'max','min'} for s in paths.values()):
        raise ValueError('incomplete path groups')
    real={p:float(v) for p,v in re.findall(r'^LOAD (\S+) (\S+)',log,re.M)}
    caps,limits=pin_loads(lib)
    if set(real)!=set(d.netpins): raise ValueError('missing load')
    violations=[]
    maxdiff=0
    for net,pins in d.netpins.items():
        loads=[]
        for pin in pins:
            if ':' not in pin: continue
            inst,p=pin.split(':')
            key=d.cells[inst][0],p
            if p in ('Z','ZN','Q'):
                if real[net]>limits[key]: violations.append(net)
            else: loads.append(caps[key])
        wire=sum(c for _,_,_,c,_ in d.edges[net])*factor
        expected=wire+max(sum(c[i] for c in loads) for i in range(2))+(3.898 if net.startswith('q') else 0)
        maxdiff=max(maxdiff,abs(real[net]-expected))
    if maxdiff>.0001: raise ValueError(('load mismatch',maxdiff))
    return dict(rc_factor=factor,spef_sha256=digest(BUILD/file),paths=dict(paths),
                max_load_fF={k:round(max(v for n,v in real.items() if n.startswith(k)),6)
                             for k in ('a_','b','en')},load_checks=len(real),
                peak_load_difference_fF=round(maxdiff,7),cap_violations=len(violations),
                transition_violations=log.count('VIOL '),
                positive_slack=all(x['slack_ns']>=0 for role in paths.values() for x in role.values()))


def report(lib,techdir):
    if digest(lib)!=LIB_SHA or any(digest(techdir/n)!=v for n,v in FILES.items()):
        raise ValueError('unexpected Nangate45 collateral')
    d=Layout(techdir).assemble()
    supplies=power(d)
    stats=audit(d)
    (BUILD/'slice.def').write_text(definition(d))
    (BUILD/'slice.v').write_text(verilog(d))
    return dict(signoff=False,method='pin-level geometry, platform layer RC, ideal clock',
                opensta=subprocess.check_output(['sta','-version'],text=True).strip(),
                script_sha256=digest(Path(__file__)),tcl_sha256=digest(TCL),
                lef_sha256=FILES,lib_sha256=digest(lib),def_sha256=digest(BUILD/'slice.def'),
                verilog_sha256=digest(BUILD/'slice.v'),physical=measure(d),audit=stats,
                function_cases=check_functions(d),supply_tap_pairs=supplies,
                timing=[sta(d,lib,factor) for factor in (1,2)],tiled=tile(techdir,lib))


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--lib',type=Path,default=LIB)
    p.add_argument('--techdir',type=Path,default=BUILD/'download')
    args=p.parse_args()
    BUILD.mkdir(parents=True,exist_ok=True)
    result=report(args.lib.resolve(),args.techdir.resolve())
    write(ROOTS/'physical07.json',result)
    print(json.dumps(result,indent=2))


if __name__=='__main__':
    main()
