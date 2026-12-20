"""Measure settled pin activity on the mapped projection with real Qwen inputs."""
import argparse
from collections import defaultdict
from graphlib import TopologicalSorter
from hashlib import sha256
from itertools import product
import json
from pathlib import Path
import re
import subprocess
import tempfile
from .projection import packets, read_real, reference
from .projection_rtl import ROOT, BUILD, sources_digest
from .projection_synth import LIB_SHA

MAPPED=BUILD/'mapped'
PHASES=['tile_0','tile_2','idle_held','idle_changing']
BLOCKS=[0,2]
MAC=4*16*4096


def pin_caps(path):
    raw=path.read_bytes()
    if sha256(raw).hexdigest()!=LIB_SHA:
        raise ValueError('wrong Liberty file')
    text=raw.decode()
    if not re.search(r'capacitive_load_unit\s*\(1,ff\)',text):
        raise ValueError('unexpected capacitance unit')
    volts=float(re.search(r'nom_voltage\s*:\s*([.0-9]+)',text)[1])
    caps={}
    for m in re.split(r'(?m)^\s*cell \(',text)[1:]:
        name=m.split(')')[0]
        for part in re.split(r'(?m)^\s*pin \(',m)[1:]:
            match=re.search(r'(?m)^\s*capacitance\s*:\s*([.0-9]+)',part)
            if match:
                caps[name,part.split(')')[0]]=float(match[1])
    return caps,volts


def truth_table(module):
    """Derive each primitive's 0/1/X behavior from the loaded cells.v."""
    ports=module['ports']
    pins=[p for p in ports if ports[p]['direction']=='input']
    out,=[p for p in ports if ports[p]['direction']=='output']
    bit=lambda p: ports[p]['bits'][0]
    drivers={c['connections']['Y'][0]:c for c in module['cells'].values()}
    def row(values):
        env={bit(p):v for p,v in zip(pins,values)}
        def logic(k):
            if k in env:
                return env[k]
            c=drivers[k]
            op=c['type']
            a=logic(c['connections']['A'][0])
            if op=='$not':
                return 2 if a==2 else 1-a
            b=logic(c['connections']['B'][0])
            if op=='$and' and 0 in (a,b): return 0
            if op=='$or' and 1 in (a,b): return 1
            if 2 in (a,b): return 2
            return {'$and':a&b,'$or':a|b,'$xor':a^b}[op]
        return str(logic(bit(out)))
    return pins,out,''.join(row(v) for v in product(range(3),repeat=len(pins)))


def make_circuit(tmp,caps):
    script='read_verilog "{}" "{}"; hierarchy -check -top ick_projection; proc; write_json net.json'
    subprocess.run(['yosys','-q','-p',script.format(MAPPED/'cells.v',MAPPED/'netlist.v')],
                   cwd=tmp,check=True)
    mods=json.loads((tmp/'net.json').read_text())['modules']
    top=mods.pop('ick_projection')
    def bus(names):
        return [b for name in names.split() for b in reversed(top['ports'][name]['bits'])]
    ins=bus('rst_n out_ready in_valid in_seq in_epoch in_last act_scales weight_scale acts weights')
    outs=bus('fault in_ready out_valid out_row out_epoch out_last out_data')
    clk,=bus('clk')
    # The interpreter implements exactly this positive-edge DFF and inverse Q.
    ff=mods['DFF_X1']
    ff_bits={k:v['bits'] for k,v in ff['ports'].items()}
    cells={c['type']:c for c in ff['cells'].values()}
    if (len(ff['cells'])!=2 or cells['$dff']['parameters']['CLK_POLARITY']!='1'
        or cells['$dff']['connections']!={'CLK':ff_bits['CK'],'Q':ff_bits['Q'],'D':ff_bits['D']}
        or cells['$not']['connections']!={'A':ff_bits['Q'],'Y':ff_bits['QN']}):
        raise ValueError('unsupported flip-flop')
    used={c['type'] for c in top['cells'].values()}
    funcs={k:truth_table(mods[k]) for k in sorted(used-{'DFF_X1'})}
    index={k:i for i,k in enumerate(funcs)}
    logic={}
    flops=[]
    loads=defaultdict(list)
    sources=set(ins)
    for c in top['cells'].values():
        k=c['type']
        con={p:v[0] for p,v in c['connections'].items()}
        for p,b in con.items():
            if c['port_directions'][p]=='input':
                if (b==clk)!=(p=='CK' and k=='DFF_X1'):
                    raise ValueError('expected direct clocks only')
                loads[b].append(caps[k,p])
        if k=='DFF_X1':
            flops.append((con['D'],con['Q'],con['QN']))
            sources.update((con['Q'],con['QN']))
        else:
            pins,y,_=funcs[k]
            logic[con[y]]=(index[k],[con[p] for p in pins])
    nodes=sources | set(logic) | {clk}
    if not set(loads).union(outs)<=nodes or len(logic)+len(flops)!=len(top['cells']):
        raise ValueError('unsupported drivers')
    ordered=TopologicalSorter({y:bits for y,(_,bits) in logic.items()}).static_order()
    with (tmp/'circuit').open('w') as f:
        print(max(nodes)+1,len(PHASES),len(funcs),len(logic),len(flops),len(ins),len(outs),file=f)
        for _,_,table in funcs.values(): print(table,file=f)
        for y in ordered:
            if y in logic:
                table,bits=logic[y]
                print(y,table,len(bits),*bits,file=f)
        for ff in flops: print(*ff,file=f)
        print(*ins,file=f)
        print(*outs,file=f)
    return loads,clk,len(logic),len(flops),set(ins)


def stimulus(tmp,real):
    data={k:v[BLOCKS] for k,v in read_real(real).items()}
    expected=reference(data)
    words=[f'{int(p,16):0752b}' for p in packets(data)]
    cycles=[0]*len(PHASES)
    total=0
    with (tmp/'vectors').open('w') as f:
        def tick(phase,src,check):
            nonlocal total
            print(phase,src,check,file=f)
            total+=1
            if phase>=0: cycles[phase]+=1
        off='-'*165
        for _ in range(3): tick(-1,'0'*800,'-'*171)
        def idle(i=-1,n=8):
            for j in range(n):
                bus=words[j] if i==3 else '0'*752
                tick(i,'110'+'0'*45+bus,'000010'+off)
        def tile(k,phase,epoch):
            for j in range(4096):
                payload=f'{j:012b}{epoch:032b}{int(j==4095)}'+words[4096*k+j]
                tick(phase,'111'+payload,'000010'+off)
            for _ in range(9): tick(phase,'110'+payload,'000000'+off)
            for row,v in enumerate(expected[k].T):
                word=int.from_bytes(v.tobytes(),'little')
                tick(phase,'110'+payload,f'000001{row:04b}{epoch:032b}{int(row==15)}{word:0128b}')
        # Prime unreset state with the other block so neither measured tile
        # immediately repeats itself. Check the warm-up tile as well.
        tile(1,-1,0xab810000)
        idle()
        tile(0,0,0xab810001)
        idle()
        tile(1,1,0xab810002)
        idle()
        idle(2,256)
        idle(3,256)
    return total,cycles,sha256(expected.tobytes()).hexdigest()


def measure(tmp,real,lib):
    digest=sources_digest()
    net_hash=sha256((MAPPED/'netlist.v').read_bytes()).hexdigest()
    mapped=json.loads((ROOT/'results/projection_mapped.json').read_text())
    if digest!=mapped['rtl_sha256'] or net_hash!=mapped['netlist_sha256']:
        raise RuntimeError('stale netlist, rerun make projection-map')
    caps,volts=pin_caps(lib)
    loads,clk,ng,nf,inputs=make_circuit(tmp,caps)
    total,cycles,output_hash=stimulus(tmp,real)
    subprocess.run(['g++','-std=c++17','-O3',ROOT/'tools/projection_activity.cpp','-o','sim'],
                   cwd=tmp,check=True)
    with (tmp/'vectors').open() as data:
        run=subprocess.run([tmp/'sim'],cwd=tmp,stdin=data,stdout=subprocess.PIPE,
                           text=True,timeout=180,check=True)
    lines=iter(run.stdout.splitlines())
    if int(next(lines))!=total:
        raise RuntimeError('short simulation')
    clock=loads.pop(clk)
    bins=[dict(data_net_rises=0,data_net_falls=0,data_pin_rises=0,data_pin_falls=0,
               excluded_unknown_pin_intervals=0,data_cap_ff=0.,input_cap_ff=0.) for _ in PHASES]
    for line in lines:
        p,b,r,f,x=map(int,line.split())
        if b not in loads: continue
        item=bins[p]
        n=len(loads[b])
        item['data_net_rises']+=r
        item['data_net_falls']+=f
        item['data_pin_rises']+=n*r
        item['data_pin_falls']+=n*f
        item['excluded_unknown_pin_intervals']+=n*x
        item['data_cap_ff']+=sum(loads[b])*r
        if b in inputs:
            item['input_cap_ff']+=sum(loads[b])*r
    for i,(item,n) in enumerate(zip(bins,cycles)):
        data=item.pop('data_cap_ff')*volts**2/1000
        at_input=item.pop('input_cap_ff')*volts**2/1000
        ck=sum(clock)*n*volts**2/1000
        item.update(cycles=n,clock_pin_rises=n*len(clock),data_pin_pJ=round(data,6),
                    of_which_primary_input_pin_pJ=round(at_input,6),
                    clock_pin_pJ=round(ck,6),total_pin_pJ_per_cycle=round((data+ck)/n,6))
        if i<2:
            item.update(mac=MAC,total_pin_fJ_per_mac=round((data+ck)*1000/MAC,6))
    if (len(clock)!=nf or bins[2]['data_net_rises'] or bins[2]['data_net_falls']
        or any(p['excluded_unknown_pin_intervals'] for p in bins)):
        raise RuntimeError('clock, idle or X coverage changed')
    if digest!=sources_digest() or net_hash!=sha256((MAPPED/'netlist.v').read_bytes()).hexdigest():
        raise RuntimeError('RTL or netlist changed during activity measurement')
    return dict(model='Qwen3-8B',blocks=BLOCKS,rtl_sha256=digest,netlist_sha256=net_hash,
                stimulus_sha256=sha256((tmp/'vectors').read_bytes()).hexdigest(),
                cells_sha256=sha256((MAPPED/'cells.v').read_bytes()).hexdigest(),
                liberty_sha256=LIB_SHA,matched_fp32=128,output_fp32_sha256=output_hash,
                clock_pins=len(clock),clock_pin_load_fF=round(sum(clock),6),
                data_pins=sum(map(len,loads.values())),data_nets=len(loads),
                dffs=nf,combinational_cells=ng,nominal_voltage_V=volts,
                method='settled before and after edge, Liberty input pin C * V^2 per rise',
                excludes=['initialization and X intervals','glitches','wire capacitance','clock tree',
                          'cell internal power','leakage','output load','external memory and I/O'],
                phases=dict(zip(PHASES,bins)))


if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--real',type=Path,default=BUILD/'real.npz')
    ap.add_argument('--lib',type=Path,default=ROOT/'build/pe/deps/verified.lib')
    args=ap.parse_args()
    with tempfile.TemporaryDirectory(prefix='ick-activity-') as tmp:
        result=measure(Path(tmp),args.real,args.lib)
    target=ROOT/'results/projection_activity.json'
    target.write_text(json.dumps(result,indent=2)+'\n')
    print(target,result['phases'])
