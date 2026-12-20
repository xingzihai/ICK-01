"""Compare all logical DEF pin sets before and after buffer insertion and CTS."""
from collections import Counter,defaultdict
from hashlib import sha256
import re
from .silicon_capacity import require
from .silicon_map import BUILD


def read(path):
    with path.open() as f:
        n=int(next(line for line in f if line.startswith('COMPONENTS ')).split()[1])
        cells={}
        for line in f:
            if line.startswith('END COMPONENTS'): break
            if line.startswith('    - '):
                _,inst,cell=line.replace('\\','').split(maxsplit=3)[:3]
                cells[inst]=cell
        require(len(cells)==n,'component count')
        count=int(next(line for line in f if line.startswith('NETS ')).split()[1])
        pin_net={}
        wires=0
        for line in f:
            if line.startswith('END NETS'): break
            if line.startswith('    - '):
                wires+=1
                net=line.split(maxsplit=2)[1]
            elif not line.startswith('      ( '):
                continue
            for inst,pin in re.findall(r'\( (\S+) (\S+) \)',line.split(' + ')[0].replace('\\','')):
                name=pin if inst=='PIN' else inst+'/'+pin
                require(name not in pin_net,'repeated DEF pin '+name)
                pin_net[name]=net
        require(wires==count,'net count')
    return cells,pin_net


def compare(part,stage):
    folder=BUILD/part
    cells,initial=read(folder/'floor.def')
    placed,final=read(folder/(stage+'.def'))
    extras=set(placed)-set(cells)
    resized=0
    joins={}
    loads=0
    for name,master in placed.items():
        if name not in extras:
            if cells[name]!=master:
                require(cells[name].rsplit('_',1)[0]==master.rsplit('_',1)[0],'logic changed '+name)
                resized+=1
            continue
        if name.startswith('clkload') and master.startswith(('sg13g2_inv_', 'sg13g2_buf_')):
            require(name+'/Y' not in final and name+'/X' not in final and name+'/A' in final,'dummy load')
            loads+=1
        else:
            require(master.startswith('sg13g2_buf_') or master=='sg13g2_dlygate4sd3_1','new logic '+name)
            source=final[name+'/A']
            target=final[name+'/X']
            require(target not in joins,'multiple buffer drivers')
            joins[target]=source
    require(set(cells)<=set(placed),'removed cell')
    def root(net):
        seen=set()
        while net in joins:
            require(net not in seen,'buffer loop')
            seen.add(net)
            net=joins[net]
        return net
    pins={p for p in final if p.split('/')[0] not in extras}
    require(pins==set(initial),'pin mismatch '+str(sorted(pins^set(initial))[:4]))
    forwards={}
    inverse={}
    for pin,wire in initial.items():
        new=root(final[pin])
        require(forwards.setdefault(wire,new)==new,'open '+pin)
        require(inverse.setdefault(new,wire)==wire,'short '+pin)
    classes=defaultdict(set)
    for pin,wire in initial.items():
        inst=pin.split('/')[0]
        if cells.get(inst) in ('sg13g2_tielo','sg13g2_tiehi'):
            classes[wire].add(cells[inst])
        if pin=='scan_enable':
            classes[wire].add('case_scan_0')
    info=dict(original=len(cells),placed=len(placed),resized=resized,
              added_buffers=len(joins),dummy_loads=loads,net_sets=len(forwards),
              pins_checked=len(pins),mismatches=0)
    return info,{p:next(iter(classes[w])) for p,w in initial.items() if len(classes[w])==1}


def exceptions(body,static):
    if not body.strip():
        return dict(checked=0,by_driver={},pins_sha256=sha256(b'').hexdigest(),dynamic=0)
    warning,*pins=body.strip().splitlines()
    pins=sorted(p.strip() for p in pins)
    require(len(pins)==int(re.search(r'(\d+) unconstrained endpoints',warning)[1])
            and len(pins)==len(set(pins)),'unconstrained count')
    drivers=Counter(static.get(pin,'dynamic') for pin in pins)
    return dict(checked=len(pins),by_driver=dict(drivers),dynamic=drivers['dynamic'],
                pins_sha256=sha256('\n'.join(pins).encode()).hexdigest())


if __name__=='__main__':
    for part,stage in (('pe','global'),('fabric','placed')):
        info,static=compare(part,stage)
        log=(BUILD/part/(stage+'_typ.log')).read_text()
        print(info,exceptions(log.split('BEGIN UNCONSTRAINED')[1].split('END UNCONSTRAINED')[0],static))
