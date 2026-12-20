"""Check and cost the extra SG13G2 weight response stage, in isolation."""
from collections import Counter
from hashlib import sha256
from pathlib import Path
import json
import os
import re
import subprocess

from .shared_common import ROOT, OUT, digest, write
from .silicon_capacity import require
from .silicon_map import LIB, SR, ABC, areas
from . import silicon_rtl as base

BUILD=ROOT/'build/pipe/weight'
RTL=ROOT/'rtl/ick_pipe_weight_store.sv'
TB=ROOT/'tests/pipe_weight_tb.sv'
RESERVE=ROOT/'tests/pipe_weight_reserve_tb.sv'
CASES={'baseline':base.WEIGHTS,'pipelined':RTL,'reserved':RTL}
MACROS={'RM_IHPSG13_1P_'+shape+'_c2_bm_bist':n for shape,n in
        [('2048x64',4),('2048x32',4),('1024x16',2)]}
VENDOR=[SR/'verilog'/(name+'.v') for name in MACROS]
LEF=[SR/'lef'/(name+'.lef') for name in MACROS]
PRIOR=OUT/'silicon_rtl.json'
MAP=OUT/'silicon_map.json'


def sources():
    files=[Path(__file__).resolve(),RTL,TB,RESERVE,base.WEIGHTS,base.WEIGHT_TB,PRIOR,MAP,
           ROOT/'tools/silicon_rtl.py',ROOT/'tools/silicon_map.py',ROOT/'tools/pe_synth.py',
           ROOT/'tools/shared_fixtures.py',ROOT/'tools/shared_bench.py',ROOT/'tools/array_dispatch.py']
    return {str(p.relative_to(ROOT)):digest(p) for p in files}


def synth(key, rtl):
    d=BUILD/key
    d.mkdir(exist_ok=True,parents=True)
    def path(p):
        return '"'+os.path.relpath(p,d)+'"'
    lib=path(LIB)
    top=rtl.stem
    ys=['read_verilog -sv -lib -DSYNTHESIS -DFUNCTIONAL '+' '.join(map(path,VENDOR)),
        f'read_verilog -sv -DICK_ARRAY_MACROS {path(rtl)}',
        *([f'chparam -set RESERVE_ON_REQUEST 1 {top}'] if key=='reserved' else []),
        f'synth -top {top} -flatten -run :fine','opt -fast -full','memory_map','opt -full',
        'techmap','opt -fast','check -assert','select -assert-none t:$mem_v2',
        *[f'select -assert-count {n} t:{name}' for name,n in MACROS.items()],
        f'dfflibmap -liberty {lib}',f'abc -script map.abc -liberty {lib} -constr abc.constr',
        'clean','hilomap -hicell sg13g2_tiehi L_HI -locell sg13g2_tielo L_LO',
        f'stat -liberty {lib}','write_json mapped.json',
        'write_verilog -noattr -nohex -nodec -noexpr netlist.v']
    (d/'map.abc').write_text(ABC+'\n')
    (d/'abc.constr').write_text('set_driving_cell sg13g2_buf_2\nset_load 6.0\n')
    (d/'map.ys').write_text('\n'.join(ys)+'\n')
    subprocess.run(['yosys','-ql','map.log','map.ys'],cwd=d,timeout=100,check=True)
    mod=json.loads((d/'mapped.json').read_text())['modules'][top]
    cells=mod['cells'].values()
    counts=Counter(c['type'] for c in cells)
    stat=float(re.findall(r'Chip area for module .*?:\s*([0-9.]+)',(d/'map.log').read_text())[-1])
    raw={b for c in cells if c['type'] in MACROS for b in c['connections']['A_DOUT']}
    require(len(raw)==416,'DOUT width')
    # DFF feedback mux is necessary for the enable. Reject any shared
    # page/slot selection before this register, or a raw output bypass.
    feedback={c['connections']['D'][0]:c['connections']['Q'][0] for c in cells
              if c['type'].startswith('sg13g2_df')}
    isolated=set()
    fanout=Counter()
    for cell in cells:
        if cell['type'] in MACROS:
            continue
        pins=cell['connections']
        for pin in pins.values():
            fanout.update(raw.intersection(pin))
        if cell['type'].startswith('sg13g2_mux2_'):
            a,b=pins['A0'][0],pins['A1'][0]
            q=feedback.get(pins['X'][0])
            if a in raw and b==q: isolated.add(a)
            if b in raw and a==q: isolated.add(b)
    require(set(fanout)==raw,'unconnected output')
    # Check connectivity on mapped combinational logic. A register or
    # macro terminates a combinational path.
    fanin={}
    for cell in cells:
        if cell['type'] in MACROS or cell['type'].startswith('sg13g2_df'):
            continue
        pins=cell['connections']
        outputs=[p for p in pins if p in ('X','Y','L_HI','L_LO')]
        require(len(outputs)==1,'unknown Liberty output convention')
        fanin[pins[outputs[0]][0]]={b for p in pins if p not in outputs for b in pins[p]}
    seen=set()
    stack=mod['ports']['w_ready']['bits'].copy()
    while stack:
        net=stack.pop()
        if net in seen: continue
        seen.add(net)
        stack.extend(fanin.get(net,()))
    deps={p:len(set(v['bits'])&seen) for p,v in mod['ports'].items() if v['direction']=='input'}
    return dict(top=top,cells=dict(sorted(counts.items())),yosys_logic_um2=stat,
                ready_cone_input_bits=deps,
                isolated_response_bits=len(isolated),max_dout_fanout=max(fanout.values()),
                outputs={s:digest(d/s) for s in ('netlist.v','mapped.json','map.ys','map.abc','abc.constr')})


def fault_harness():
    # Reuse all ordered-fill assertions, directed traffic and corrupt inputs.
    # Shift only the response scoreboard, leaving the SRAM pin monitor at issue.
    checks=''
    for bank in range(2):
        b=f'dut.bank[{bank}]'
        read=f'(rst_n && locked && rd_en && dut.reader=={bank})'
        write=f'(rst_n && w_valid && ready && error==0 && w_slot=={bank})'
        for page in range(2):
            for part in ('wide','narrow'):
                checks+=base.inspect_pins(f'{b}.page[{page}].{part}',f'({read} && rd_addr[11]=={page})',
                                     f'({write} && w_seq[11]=={page})',
                                     f'{read} ? rd_addr[10:0] : w_seq[10:0]')
        checks+=base.inspect_pins(b+'.scale_ram',f'({read} && rd_addr[2:0]==0)',
                             f'({write} && w_seq[2:0]==0)',
                             read+" ? {1'b0,rd_addr[11:3]} : {1'b0,w_seq[11:3]}")
    shift="""
            if (rst_n && prev_pending) begin
                returned_data = expected_data;
                if (prev_head) returned_scale = expected_scale;
            end
            prev_pending = rst_n && locked && rd_en;
            prev_head = rd_addr[2:0]==0;
"""
    return base.substitute(base.WEIGHT_TB,[
        ('ick_weight_store dut(.*);',"""reg prev_pending=0, prev_head;
    reg [95:0] returned_data;
    reg [15:0] returned_scale;
    ick_pipe_weight_store dut(.advance(1'b1),.*);"""),
        ('if (lock_match!==hit',checks+shift+'            if (lock_match!==hit'),
        ('if (known_data && rd_data!==expected_data)','if (rd_data!==returned_data)'),
        ('if (known_scale && rd_scale!==expected_scale)','if (rd_scale!==returned_scale)'),
        ('cycles,rd_data,expected_data','cycles,rd_data,returned_data'),
        ('cycles,rd_scale,expected_scale','cycles,rd_scale,returned_scale')])


def faults(model):
    d=BUILD/'faults'
    d.mkdir(exist_ok=True,parents=True)
    tb=d/'fault_tb.sv'
    tb.write_text(fault_harness())
    log=base.icarus(d,model,base.WEIGHT_TB.stem,[RTL,tb])
    (d/'sim.log').write_text(log)
    fields=('cycles commits grants weight_reads scale_reads no_request_after_first_read '
            'concurrent_read_write_cycles blocked_fill_cycles reads_after_fault fault_cases').split()
    row,=[s for s in log.splitlines() if s.startswith('PASS ')]
    counts=dict(zip(fields,map(int,row.split()[1:]),strict=True))
    cases=Counter(int(s.split()[1]) for s in log.splitlines() if s.startswith('FAULT '))
    return dict(coverage=counts,cases_by_error=[cases[i] for i in range(1,8)],
                checked_macros=10,harness_sha256=digest(tb))


def transitions(words):
    # Both slots are fully primed, ending with slot 1. A changed page can
    # have a different previous value from the visible output bus.
    mask=(1<<96)-1
    last_word=words[8191]&mask
    last_scale=words[8184]>>96
    for bank in (0,1):
        seq=words[bank*4096:bank*4096+4096]
        prev=[seq[2047]&mask,seq[4095]&mask]
        scale=seq[4088]>>96
        data_xor=scale_xor=bus_xor=0
        for k,word in enumerate(seq):
            page=k//2048
            code=word&mask
            data_xor+=(prev[page]^code).bit_count()
            bus_xor+=(last_word^code).bit_count()
            last_word=prev[page]=code
            if k%8==0:
                scale_xor+=(scale^(word>>96)).bit_count()
                bus_xor+=(last_scale^(word>>96)).bit_count()
                last_scale=scale=word>>96
        yield dict(slot=bank,page_enables=4096,scale_enables=512,page_flips=data_xor,
                   scale_flips=scale_xor,bus_flips=bus_xor)


def replay(model):
    d=BUILD/'sim'
    d.mkdir(parents=True,exist_ok=True)
    base.packets(d,base.load(base.FIXTURE))
    log=base.icarus(d,model,TB.stem,[base.WEIGHTS,RTL,TB])
    (d/'sim.log').write_text(log)
    labels=('cycles issued retired scale_retired concurrent_reads_writes stalls stalled_pending '
            'stalled_writes bubbles aborted same_slot_replacement release_with_read '
            'reacquired_while_pending').split()
    row,=[s for s in log.splitlines() if s.startswith('PASS ')]
    coverage=dict(zip(labels,map(int,row.split()[1:]),strict=True))
    labels='slot page_enables scale_enables page_flips scale_flips bus_flips'.split()
    profiles=[dict(zip(labels,map(int,s.split()[1:]),strict=True))
              for s in log.splitlines() if s.startswith('PROFILE ')]
    expected=list(transitions([int(s,16) for s in (d/'w.hex').read_text().splitlines()]))
    require(profiles==expected,'independent packet transition count mismatch')
    return dict(coverage=coverage,profiles=profiles,w_hex_sha256=digest(d/'w.hex'),
                fixture_sha256=digest(base.FIXTURE))


def libraries():
    old=json.loads(MAP.read_text())['source_sha256']
    return {str(p.relative_to(ROOT)):old[str(p.relative_to(ROOT))] for p in (LIB,*VENDOR,*LEF)}


def analyze(raw):
    prior=json.loads(PRIOR.read_text())
    require(raw['models']==prior['model_sha256']==base.PINNED and
            raw['libraries']==libraries() and raw['yosys']==prior['versions']['yosys'],'unmatched technology')
    require(raw['reservation']==dict(cycles=8201,blocked=4101,writes=4098,grants=2),
            'reservation coverage')
    f=raw['faults']
    checks={k:v for k,v in prior['weights'].items() if k not in ('pin_checked_macros','harness_sha256')}
    checks['no_request_after_first_read']=checks.pop('held_output_cycles')
    require(f['checked_macros']==10 and f['cases_by_error']==[2,2,1,8,1,1,1] and
            f['coverage']==checks and f['harness_sha256']==sha256(fault_harness().encode()).hexdigest(),
            'fault and pin regression')
    replayed=raw['replay']
    require(replayed['fixture_sha256']==prior['array']['fixture_sha256'],'wrong W fixture')
    cov=replayed['coverage']
    require(cov['issued']==cov['retired']+cov['aborted'] and cov['aborted']==2 and
            cov['reacquired_while_pending']==cov['release_with_read']==2 and
            cov['concurrent_reads_writes']==8192 and cov['same_slot_replacement']==4096 and
            cov['stalled_pending']>=4096 and cov['bubbles']>0,'incomplete stalls, handover or reset')
    runs=raw['runs']
    a=raw['unit_um2']
    require(set(a)==set().union(*(m['cells'] for m in runs.values())) and all(v>0 for v in a.values()),
            'cell area library')
    areas_by_design={}
    for key,path in CASES.items():
        r=runs[key]
        c=r['cells']
        require(r['top']==path.stem and {k:c[k] for k in MACROS}==MACROS and
                r['max_dout_fanout']==1 and r['isolated_response_bits']==(0 if key=='baseline' else 416),
                'technology mapping changed')
        deps=r['ready_cone_input_bits']
        require(deps['lock_tile']==deps['lock_epoch']==(0 if key=='reserved' else 32)
                and deps['lock_valid']==deps['lock_slot']==1,'ready lookup dependency')
        logic=round(sum(a[k]*n for k,n in c.items() if k not in MACROS),4)
        macros=round(sum(a[k]*n for k,n in MACROS.items()),4)
        require(abs(logic-r['yosys_logic_um2'])<0.001,'inconsistent mapped area')
        areas_by_design[key]=dict(standard_cells=sum(c.values())-10,
                dffs=sum(n for k,n in c.items() if k.startswith('sg13g2_df')),
                logic_um2=logic,sram_um2=macros,combined_um2=round(logic+macros,4))
    delta={k:round(areas_by_design['pipelined'][k]-v,4) for k,v in areas_by_design['baseline'].items()}
    delta['store_area_increase_pct']=round(100*delta['logic_um2']/areas_by_design['baseline']['combined_um2'],6)
    require(delta['sram_um2']==0 and delta['dffs']==419,'unexpected storage change')
    reserved={k:round(areas_by_design['reserved'][k]-v,4) for k,v in areas_by_design['baseline'].items()}
    reserved['store_area_increase_pct']=round(100*reserved['logic_um2']/areas_by_design['baseline']['combined_um2'],6)
    profiles=replayed['profiles']
    require([p['slot'] for p in profiles]==[0,1],'missing slot')
    for p in profiles:
        require((p['page_enables'],p['scale_enables'])==(4096,512) and
                0<p['page_flips']<=4096*96 and 0<p['scale_flips']<=512*16 and
                0<p['bus_flips']<=4096*96+512*16,'incomplete profile')
    enabled=4096*96+512*16
    activity=dict(sram_data_bits=384,sram_scale_bits=32,enabled_register_bits_per_wave=enabled,
                  all_register_bits_per_4096_reads=4096*416,
                  enabled_fraction=round(enabled/(4096*416),8),
                  response_flips=sum(p['page_flips']+p['scale_flips'] for p in profiles),
                  output_flips=sum(p['bus_flips'] for p in profiles))
    return dict(source_sha256=sources(),raw=raw,totals=areas_by_design,delta=delta,reserved_delta=reserved,
                extra_advance_edges=1,activity=activity,includes_placement=False,
                includes_clock_tree=False,measured_power=False,signoff=False)


def generate():
    before=sources()
    lib={str(p.relative_to(ROOT)):digest(p) for p in (LIB,*VENDOR,*LEF)}
    model=base.models(base.PDK)
    model_hash={p.name:digest(p) for p in model}
    require(lib==libraries() and model_hash==base.PINNED,'unrecognized PDK')
    runs={key:synth(key,path) for key,path in CASES.items()}
    d=BUILD/'reservation'
    d.mkdir(parents=True,exist_ok=True)
    log=base.icarus(d,model,RESERVE.stem,[RTL,RESERVE])
    (d/'sim.log').write_text(log)
    row,=[x for x in log.splitlines() if x.startswith('RESERVE ')]
    reservation=dict(zip(('cycles','blocked','writes','grants'),map(int,row.split()[1:]),strict=True))
    unit=areas()
    raw=dict(models=model_hash,libraries=lib,runs=runs,
             yosys=subprocess.check_output(['yosys','-V'],text=True).strip(),
             unit_um2={k:unit[k] for k in sorted(set().union(*(r['cells'] for r in runs.values())))},
             replay=replay(model),faults=faults(model),reservation=reservation)
    result=analyze(raw)
    require(result['source_sha256']==before,'input changed during verification')
    return result


def verify_weight(r):
    """Audit the archived pair without accessing the PDK, tools or NPZ."""
    fingerprint=sha256(json.dumps(r['raw'],sort_keys=True).encode()).hexdigest()
    require(fingerprint=='29362bf2d4d68abe74038361fa8a2e7aa98a69f885109619efaf8b4f209a5bab',
            'unexpected SG13G2 netlists or simulation evidence')
    require(r==analyze(r['raw']),'stale pipeline evidence or arithmetic')
    return True


if __name__=='__main__':
    os.environ['PATH']=str(ROOT/'build/eda/usr/bin')+os.pathsep+os.environ['PATH']
    result=generate()
    verify_weight(result)
    write(OUT/'pipe_weight.json',result)
    print(result['delta'],result['activity'])
