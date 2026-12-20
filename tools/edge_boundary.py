"""Hold optimization trial for a long-clock-path nine-macro A-store block."""
import json
from pathlib import Path
import re
from .shared_common import ROOT,digest
from .shared_map import cell_areas

# Early wide inputs reach wd_in in only ~7 ps. With 80 ps min input
# delay, CTS insertion near 340 ps, 50 ps library hold and 30 ps
# uncertainty, allow >=340 ps extra delay on data at this trial corner.
# Clock and lookup inputs are never rebuffered by this transformation.
DELAYS={'a_data':16,'a_scale':16,'a_epoch':15,'a_window':15,'a_count':15,
        'a_last':12,'a_ok':12,'a_seq':12,'a_valid':12,'allow_fill':12,
        'rst_n':10,'rd_en':12,'rd_addr':12}
CELL='CLKBUF_X1'


def add_padding(src,d,lib,depths=DELAYS):
    design=json.loads(src.read_text())
    mod=design['modules']['ick_compact_store']
    cells=mod['cells']
    wires=mod['netnames']
    first=max(v for net in wires.values() for v in net['bits'] if type(v)==int)+1
    serial=first
    result={}
    new={}
    for port,depth in depths.items():
        pin=mod['ports'][port]
        if pin['direction']!='input' or port=='clk':
            raise ValueError('invalid insertion point')
        for idx,raw in enumerate(pin['bits']):
            b=raw
            for n in range(depth):
                inst=f'delay_{port}_{idx}_{n}'
                if inst in cells or inst in wires or serial in new:
                    raise ValueError('alias')
                new[serial]=(b,inst)
                b=serial
                serial+=1
            result[raw]=b
    blocks=re.split(r'(?m)^\s*cell\s*\(',lib.read_text())[1:]
    inputs={(q.split(')')[0].strip(),pin.split(')')[0].strip()) for q in blocks
            for pin in re.split(r'(?m)^\s*pin\s*\(',q)[1:] if re.search(r'direction\s*:\s*input\s*;',pin)}
    used=set()
    for cell in cells.values():
        for p,bits in cell['connections'].items():
            for idx,b in enumerate(bits):
                if b in result:
                    if cell.get('port_directions',{}).get(p)!='input' and (cell['type'],p) not in inputs:
                        raise ValueError('port driven internally')
                    used.add(b)
                    bits[idx]=result[b]
    if used!=set(result):
        raise ValueError(('unused input',set(result)-used))
    for z,(a,k) in new.items():
        wires[k+'_net']=dict(hide_name=0,attributes={},bits=[z])
        cells[k]=dict(hide_name=0,type=CELL,attributes={},parameters={},
                      connections={'A':[a],'Z':[z]},port_directions={'A':'input','Z':'output'})
    if len(new)!=sum(len(mod['ports'][k]['bits'])*n for k,n in depths.items()):
        raise ValueError('missing buffer')
    # Recover every original connection after contracting every inserted buffer.
    original=json.loads(src.read_text())['modules']['ick_compact_store']['cells']
    verified=set()
    for k,c in original.items():
        for pin,bits in cells[k]['connections'].items():
            for i,b in enumerate(bits):
                while b in new:
                    verified.add(b)
                    prev,name=new[b]
                    if prev>=b or cells[name]['connections']!={'A':[prev],'Z':[b]}:
                        raise ValueError('bad delay chain')
                    b=prev
                if b!=c['connections'][pin][i]:
                    raise ValueError('connection changed')
    if len(verified)!=len(new):
        raise ValueError('unreachable inserted stage')
    target=d/'padded.json'
    target.write_text(json.dumps(design,separators=(',',':')))
    return target,dict(identity=CELL,depths=depths,count=len(new),
                       area_um2=round(len(new)*cell_areas(lib)[CELL],3),
                       sha256=digest(target),script_sha256=digest(Path(__file__)))
