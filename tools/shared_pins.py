"""Resolve each activation pin to actual sinks in the hierarchical standard-cell map."""
from collections import defaultdict
from functools import lru_cache
import json
import re
from .shared_common import BUILD,ROOT,digest
from .projection_synth import LIB_SHA


def loads(lib=ROOT/'build/pe/deps/verified.lib',directory=BUILD/'group8_r0'):
    if digest(lib)!=LIB_SHA:
        raise ValueError('liberty mismatch')
    mods=json.loads((directory/'mapped.json').read_text())['modules']
    cells={}
    for text in re.split(r'(?m)^\s*cell\s*\(',lib.read_text())[1:]:
        name=text.split(')')[0].strip()
        cells[name]={}
        for raw in re.split(r'(?m)^\s*pin\s*\(',text)[1:]:
            val=re.search(r'\bcapacitance\s*:\s*([.\d]+)',raw)
            if val:
                cells[name][raw.split(')')[0].strip()]=float(val[1])
    fanout=defaultdict(list)
    for name,mod in mods.items():
        for cell in mod['cells'].values():
            for pin,bits in cell['connections'].items():
                if pin in cells.get(cell['type'],{}) or cell.get('port_directions',{}).get(pin)=='input':
                    for j,b in enumerate(bits):
                        fanout[name,b].append((cell['type'],pin,j))
    @lru_cache(None)
    def cap(mod,pin,i):
        if mod in cells:
            return cells[mod][pin]
        bit=mods[mod]['ports'][pin]['bits'][i]
        return sum(cap(*p) for p in fanout[mod,bit])
    result=[cap('ick_projection','acts',i) for i in range(512)]*2
    result+=[cap('ick_projection','act_scales',i) for i in range(128)]*2
    if not min(result)>0:
        raise ValueError('unloaded pin')
    return result
