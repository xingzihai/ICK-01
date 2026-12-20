"""Deterministic post-map fanout repair, structural comparison and array STA."""
import argparse
from collections import Counter, defaultdict
from hashlib import sha256
import json
from pathlib import Path
import re
import subprocess

from .array_rtl import BUILD, ROOT, rtl_digest
from .array_sta import NET, SDC, TCL, digest, timing
from .projection_synth import LIB_SHA

DEST=BUILD/'buffered'
REPORT=ROOT/'results/array_buffered.json'
STA_REPORT=ROOT/'results/array_buffered_timing.json'
BUFS=('BUF_X1','BUF_X2')
FANOUT=8


def libraries(lib):
    """Require exact single-input identity functions in the locked library."""
    if digest(lib)!=LIB_SHA:
        raise ValueError('unverified standard-cell library')
    area={}
    for body in re.split(r'(?m)^\s*cell\s*\(',lib.read_text())[1:]:
        cell=body.split(')')[0]
        if cell not in BUFS:
            continue
        if re.findall(r'\bfunction\s*:\s*"([^"]+)"',body)!=['A']:
            raise ValueError('non-identity buffer '+cell)
        area[cell]=float(re.search(r'\barea\s*:\s*([.\d]+)',body)[1])
    if set(area)!=set(BUFS):
        raise ValueError('buffer not found')
    return area


def canonical(top,added):
    """Hash connectivity by named driver, independent of Yosys integer bit IDs.

    Bypass only explicitly listed new identity buffers. Retain all sequential
    cells, previous buffers, macros, pin indices, parameters and external ports.
    Every original input pin and top-level output must see the same source.
    """
    cells=top['cells']
    if not added<=cells.keys():
        raise ValueError('missing buffer after serialization')
    drivers={x:('constant',x) for x in '01xz'}
    bypass={}
    visited=set()
    used=Counter()
    def drive(bit,source):
        if bit in drivers or bit in bypass or type(bit)!=int:
            raise ValueError('duplicate driver or constant driven')
        drivers[bit]=source
    for p,v in top['ports'].items():
        if v['direction']=='input':
            for i,b in enumerate(v['bits']): drive(b,('input',p,i))
    for name,c in cells.items():
        dirs=c['port_directions']
        if name in added:
            if (c['type'] not in BUFS or dirs!={'A':'input','Z':'output'}
                    or c['parameters'] or set(c['connections'])!={'A','Z'}):
                raise ValueError('unexpected inserted element '+name)
            a,=c['connections']['A']
            z,=c['connections']['Z']
            if z in drivers or z in bypass or type(z)!=int:
                raise ValueError('invalid buffer output')
            bypass[z]=a
            continue
        for p,bits in c['connections'].items():
            if dirs[p]=='output':
                for i,b in enumerate(bits): drive(b,('cell',name,p,i))
    def origin(bit):
        if bit in bypass:
            visited.add(bit)
            used[bit]+=1
            bit=bypass[bit]
            if bit in bypass:
                raise ValueError('unexpected chain or cycle')
        return drivers[bit]
    h=sha256()
    def include(row):
        h.update(json.dumps(row,separators=(',',':'),sort_keys=True).encode()+b'\n')
    for p,v in sorted(top['ports'].items()):
        include(['port',p,{k:x for k,x in v.items() if k!='bits'},[origin(b) for b in v['bits']]])
    pins=0
    for name,c in sorted(cells.items()):
        if name in added: continue
        inputs={}
        for p,bits in c['connections'].items():
            if c['port_directions'][p]=='input':
                if p in ('clk','CK') and any(b in bypass for b in bits):
                    raise ValueError('clock topology changed')
                pins+=len(bits)
            inputs[p]=[origin(b) for b in bits]
        include(['instance',name,c['type'],c['parameters'],c['port_directions'],inputs])
    if visited!=bypass.keys() or max(used.values(),default=0)>FANOUT:
        raise ValueError('unused or overloaded new buffer')
    return dict(sha256=h.hexdigest(),original_cells=len(cells)-len(added),
                compared_cell_input_bits=pins,
                compared_output_bits=sum(len(v['bits']) for v in top['ports'].values()
                                         if v['direction']=='output'))


def rewrite(top,baseline):
    """Split overloaded nets, and give primary-to-RAM data paths a delay stage."""
    cells=top['cells']
    loads=defaultdict(list)
    direct=defaultdict(list)
    inputs={b for p in top['ports'].values() if p['direction']=='input' for b in p['bits']}
    next_bit=1+max(b for n in top['netnames'].values() for b in n['bits'] if type(b)==int)
    for name,c in cells.items():
        for pin,bits in c['connections'].items():
            if c['port_directions'][pin]!='input': continue
            for i,b in enumerate(bits):
                loads[b].append((name,pin,i))
                if b in inputs and pin=='wd_in' and c['type'].startswith('fakeram45_'):
                    direct[b].append((name,pin,i))
    targets={}
    for run in baseline['runs']:
        for row in run['max_capacitance']['drivers']+run['slew_nets']:
            name,pin=row['driver'].rsplit('/',1)
            cell=cells[name]
            if cell['type']!=row['cell'] or cell['port_directions'][pin]!='output':
                raise ValueError('unexpected baseline driver')
            b,=cell['connections'][pin]
            targets[b]=loads[b]
    number=len(targets)
    if targets.keys() & direct.keys():
        raise ValueError('internal and primary drivers overlap')
    targets.update(direct)
    added=set()
    stats=Counter()
    branch_sizes=Counter()
    for b,pins in sorted(targets.items()):
        if not pins or any(p in ('clk','CK') for _,p,_ in pins):
            raise ValueError('no sink or protected clock')
        # Adjacent names keep loads on one bank/page together where possible.
        pins=sorted(pins)
        for offset in range(0,len(pins),FANOUT):
            branch=pins[offset:offset+FANOUT]
            index=len(added)
            name=f'ick_repair_buf_{index:05d}'
            net=f'ick_repair_net_{index:05d}'
            if name in cells or net in top['netnames']:
                raise ValueError('reserved repair name already used')
            z=next_bit+index
            kind=BUFS[int(len(branch)>4)]
            cells[name]=dict(hide_name=0,type=kind,parameters={},attributes={},
                             port_directions={'A':'input','Z':'output'},
                             connections={'A':[b],'Z':[z]})
            top['netnames'][net]=dict(hide_name=0,bits=[z],attributes={})
            for dest,p,i in branch:
                bits=cells[dest]['connections'][p]
                if bits[i]!=b:
                    raise ValueError('input pin changed twice')
                bits[i]=z
            added.add(name)
            stats[kind]+=1
            branch_sizes[len(branch)]+=1
    return added,dict(split_internal_nets=number,primary_write_nets=len(direct),
                      primary_write_pins=sum(map(len,direct.values())),buffer_cells=dict(stats),
                      fanout_histogram=dict(sorted(branch_sizes.items())),max_fanout=FANOUT)


def yosys(name,commands):
    script=DEST/f'{name}.ys'
    script.write_text('\n'.join(commands)+'\n')
    subprocess.run(['yosys','-ql',name+'.log',script.name],cwd=DEST,check=True,timeout=300)


def buffer(lib,memdir):
    area=libraries(lib)
    mapped=json.loads((ROOT/'results/array_mapped.json').read_text())
    baseline_path=ROOT/'results/array_timing.json'
    baseline=json.loads(baseline_path.read_text())
    if (mapped['netlist_sha256']!=digest(NET) or mapped['rtl_sha256']!=rtl_digest()
            or baseline['netlist_sha256']!=digest(NET) or baseline['sdc_sha256']!=digest(SDC)
            or baseline['tcl_sha256']!=digest(TCL) or baseline['liberty_sha256']!=LIB_SHA):
        raise ValueError('stale baseline, rerun the array mapping and timing checks')
    DEST.mkdir(parents=True,exist_ok=True)
    # Use mapped.json for macro declarations only. Re-read the actual Verilog
    # so baseline STA instance names and structural comparison are unambiguous.
    prelude=['read_json ../mapped/mapped.json','delete ick_array',
             f'read_liberty -lib -ignore_miss_func -ignore_miss_dir "{lib.resolve()}"']
    check=['hierarchy -check -top ick_array','check -assert']
    export='write_verilog -noattr -noexpr -nohex -nodec '
    yosys('original',prelude+['read_verilog ../mapped/netlist.v']+check+
          ['write_json original.json',export+'canonical.v'])
    if digest(DEST/'canonical.v')!=digest(NET):
        raise ValueError('original netlist does not round-trip exactly')
    design=json.loads((DEST/'original.json').read_text())
    top=design['modules']['ick_array']
    if Counter(c['type'] for c in top['cells'].values())!=mapped['cell_counts']:
        raise ValueError('cell census disagrees with mapper')
    original=canonical(top,set())
    added,stats=rewrite(top,baseline)
    if canonical(top,added)!=original:
        raise ValueError('post-edit graph mismatch')
    (DEST/'buffered.json').write_text(json.dumps(design,separators=(',',':')))
    del top,design
    yosys('verify',['read_json buffered.json']+check+[export+'netlist.v','design -reset']+
          prelude+['read_verilog netlist.v']+check+['write_json reread.json'])
    reread=json.loads((DEST/'reread.json').read_text())['modules']['ick_array']
    if canonical(reread,added)!=original:
        raise ValueError('emitted Verilog connection mismatch')
    counts=Counter(c['type'] for c in reread['cells'].values())
    if counts!=Counter(mapped['cell_counts'])+Counter(stats['buffer_cells']):
        raise ValueError('unexpected cell changes')
    del reread
    extra=sum(n*area[k] for k,n in stats['buffer_cells'].items())
    result=dict(mapped,source_netlist_sha256=digest(NET),netlist_sha256=digest(DEST/'netlist.v'),
                source_timing_sha256=digest(baseline_path),buffer_script_sha256=digest(Path(__file__)),
                buffering_yosys=subprocess.check_output(['yosys','-V'],text=True).strip(),
                cell_counts=dict(sorted(counts.items())),repair=stats,
                added_area_um2=round(extra,3),logic_area_um2=round(mapped['logic_area_um2']+extra,3),
                cell_plus_macro_um2=round(mapped['cell_plus_macro_um2']+extra,3),
                macro_fraction=mapped['macro_area_um2']/(mapped['cell_plus_macro_um2']+extra),
                structural_check=dict(**original,matched_after_verilog_reimport=True,
                                      contracted_identity_buffers=len(added),
                                      byte_identical_original_roundtrip=True))
    print('Inserted buffers',stats,'area delta',extra,'graph',original,flush=True)
    result_sta=timing(lib,memdir,netlist=DEST/'netlist.v',mapped=result)
    if digest(NET)!=result['source_netlist_sha256'] or digest(baseline_path)!=result['source_timing_sha256']:
        raise ValueError('source design or timing changed during buffering')
    REPORT.write_text(json.dumps(result,indent=2,allow_nan=False)+'\n')
    STA_REPORT.write_text(json.dumps(result_sta,indent=2,allow_nan=False)+'\n')
    return result_sta


if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--lib',type=Path,default=ROOT/'build/pe/deps/verified.lib')
    ap.add_argument('--memdir',type=Path,default=BUILD/'lib')
    args=ap.parse_args()
    runs=buffer(args.lib,args.memdir)['runs']
    if runs[0]['period_ns']!=4.0 or not runs[0]['passes_screen']:
        raise SystemExit('buffered 4 ns pre-layout screen failed')
