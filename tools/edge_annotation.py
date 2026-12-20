"""Match all multi-terminal DEF signal nets to SPEF and check every STA exclusion."""
import argparse
import re
from pathlib import Path
from collections import Counter
from .edge_common import OUT,BUILD,ROOT,digest
from .shared_common import write


def coverage(de,spef,sta):
    net=de.split('\nNETS ')[1].split('END NETS')[0]
    rows=net.split('\n    - ')[1:]
    if len(rows)!=int(net.split()[0]):
        raise ValueError('incomplete DEF nets')
    netmap={r.split()[0]:re.findall(r'\( (\S+) (\S+) \)',r.split(' + ')[0]) for r in rows}
    if len(netmap)!=len(rows) or not all(netmap.values()):
        raise ValueError('missing or duplicate net')
    singles={k:v[0] for k,v in netmap.items() if len(v)==1}
    names=dict(re.findall(r'^\*(\d+) (\S+)$',spef,re.M))
    dn=[names[i].replace('\\.','.') for i in re.findall(r'^\*D_NET \*(\d+)',spef,re.M)]
    if len(set(dn))!=len(dn) or set(dn)!=set(netmap)-set(singles):
        raise ValueError('SPEF net coverage mismatch')
    missing,body,partial=re.search(r'Found (\d+) unannotated drivers\.\n(.*?)Found (\d+) partially unannotated drivers\.',sta,re.S).groups()
    pins={tuple(v.strip().rsplit('/',1)) for v in body.splitlines()}
    if int(missing)!=len(pins) or int(partial)!=0:
        raise ValueError('incomplete timing annotation')
    # Every exclusion must be an unconnected output of a mapped cell or
    # attached only to its own one-terminal DEF net. No loaded output is waived.
    drivers={p for ports in netmap.values() if len(ports)>1 for p in ports}
    if drivers & pins or not set(singles.values())<=pins:
        raise ValueError('unannotated loaded pin')
    cells=dict(re.findall(r'^    - (\S+) (\S+) ',de.split('\nCOMPONENTS ')[1].split('END COMPONENTS')[0],re.M))
    kinds=Counter()
    for inst,pin in pins:
        if cells[inst].startswith('DFF_X') and pin=='QN':
            kinds['unused_complement']+=1
        elif cells[inst]=='LOGIC1_X1' and pin=='Z':
            kinds['unused_tie']+=1
        elif re.fullmatch('clkload[0-9]+',inst) and cells[inst].startswith('INV_X') and pin=='ZN':
            kinds['dummy_load_output']+=1
        else:
            raise ValueError((inst,pin,cells[inst]))
    return dict(signal_nets=len(rows),loaded_nets=len(dn),single_terminal_nets=len(singles),
                unused_outputs=kinds,partially_missing=0,loaded_missing=0)


def report(variant):
    d=BUILD/variant
    inputs=['routed.def','store.spef','detailed.log']
    r=coverage(*[(d/f).read_text() for f in inputs])
    text=(d/'road.log').read_text()
    vias=re.findall(r'^Total number of vias = (\d+)',text,re.M)
    lengths=re.findall(r'^Total wire length = (\d+) um',text,re.M)
    drc=[int(n) for n in re.findall(r'\[INFO DRT-0199\]\s+Number of violations = (\d+)',text)]
    if not drc or drc[-1] or (d/'store.drc').read_text().strip() or 'EDGE_STORE_ROUTED' not in text:
        raise ValueError('incomplete detailed route')
    return dict(script_sha256=digest(Path(__file__)),files={f:digest(d/f) for f in [*inputs,'road.log']},
                drc_history=drc,wire_um=int(lengths[-1]),vias=int(vias[-1]),**r)


if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('variant',choices=['padded','trim'])
    v=ap.parse_args().variant
    result=report(v)
    write(OUT/f'edge_{v}_annotation.json',result)
    print(result)
