"""Validate the 100-macro SG13G2 array using unmodified IHP FUNCTIONAL models."""
import argparse
from collections import Counter
import json
import os
from pathlib import Path
import re
import shutil
import subprocess

from .edge_bench import validate
from .shared_common import ROOT, OUT, digest, write, run, verilator
from .shared_fixtures import load, OUT as FIXTURE
from .shared_bench import packets
from .silicon_rtl_source import FILES, WEIGHTS, ACTIVATIONS, verify

BUILD = ROOT/'build/silicon/rtl'
PDK = ROOT/'build/silicon/pdk/catalog/ihp-sg13g2/libs.ref/sg13g2_sram'
CORE = 'RM_IHPSG13_1P_core_behavioral_bm_bist.v'
SHAPES = {'2048x64':32, '2048x32':32, '1024x16':16, '256x64':20}
MACROS = {f'RM_IHPSG13_1P_{k}_c2_bm_bist':n for k,n in SHAPES.items()}
TESTS = ROOT/'tests'
EDGE = TESTS/'edge_tb.sv'
WEIGHT_TB = TESTS/'weight_store_tb.sv'
ACT_TB = TESTS/'compact_store_tb.sv'
MACRO_TB = TESTS/'silicon_rtl_macro_tb.sv'


def models(pdk):
    return [pdk/'verilog'/n for n in (CORE,*(k+'.v' for k in MACROS))]


def substitute(src, replacements):
    text = src.read_text()
    for before, after in replacements:
        if text.count(before)!=1:
            raise ValueError('stale harness: '+before)
        text = text.replace(before,after)
    return text


def full(directory, model, fixture):
    data=load(fixture)
    packets(directory,data)
    test=substitute(EDGE,[('ick_edge_array #(.NARROW(NARROW),','ick_silicon_array #('),
                          ('parameter bit NARROW=0,GATING=1','parameter bit GATING=1')])
    tb=directory/'array_tb.sv'
    tb.write_text(test)
    exe,env=verilator()
    # In these pinned IHP wrappers SYNTHESIS suppresses the simulation #0
    # A_DLY assertion only. Icarus separately runs that assertion unmodified.
    flags=['-DFUNCTIONAL','-DSYNTHESIS']
    run([exe,'--binary','--timing','-j','2',*flags,'--top-module','edge_tb',
         *model,*FILES,tb],directory,env,timeout=1200)
    log=run([directory/'obj_dir/Vedge_tb'],directory,env,timeout=720)
    (directory/'full.log').write_text(log)
    result=validate('wide',log,(directory/'observed.txt').read_text(),data[-1])
    prior=json.loads((OUT/'edge_wide.json').read_text())
    if any(v!=prior[k] for k,v in result.items()) or result['matched']!=6752:
        raise ValueError('official macro replay differs from v0.7')
    return dict(**result,fixture_sha256=digest(fixture),harness_sha256=digest(tb),
                matches_v07_all_jobs=True,main_fp32=4096,extra_fp32=result['matched']-4096)


def icarus(directory, model, top, files, defs=(), bad_dly=False):
    compiler = shutil.which('iverilog')
    runtime = shutil.which('vvp')
    lib = os.environ.get('IVL_DIR')
    usr = ROOT/'build/eda/usr'
    if not lib and Path(compiler).resolve()==(usr/'bin/iverilog').resolve():
        lib=str(usr/'lib/x86_64-linux-gnu/ivl')
    run([compiler,*(['-B',lib] if lib else []),'-g2012','-DFUNCTIONAL',*defs,
         '-s',top,'-o','sim',*model,*files],directory)
    result=subprocess.run([runtime,*(['-M',lib] if lib else []),'-N','sim'],cwd=directory,
                          text=True,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,timeout=300)
    text=result.stdout
    if bad_dly:
        if result.returncode!=1 or 'ERROR: A_DLY must' not in text or 'MACRO ' in text:
            raise ValueError('missing official A_DLY guard: '+text[-500:])
    elif result.returncode or 'ERROR:' in text or 'FATAL:' in text:
        raise RuntimeError(top+' failed: '+text[-1500:])
    return text


def truth_tables(directory,model):
    checks={}
    for cell,(shape,instances) in zip(MACROS,SHAPES.items(),strict=True):
        depth,width=map(int,shape.split('x'))
        args=[f'-DIHP_CELL={cell}',f'-DDEPTH={depth}',f'-DWD={width}']
        positive=icarus(directory,model,MACRO_TB.stem,[MACRO_TB],args)
        negative=icarus(directory,model,MACRO_TB.stem,[MACRO_TB],args+['-DBAD_DLY'],True)
        (directory/(shape+'.log')).write_text(positive)
        (directory/(shape+'.expected_stop.log')).write_text(negative)
        d,w,n=map(int,re.findall(r'^MACRO (\d+) (\d+) (\d+)$',positive,re.M)[0])
        if not (d==depth and w==width and n>2*depth+2*width):
            raise ValueError('bad macro coverage '+shape)
        checks[cell]=dict(depth=d,width=w,instances=instances,checked_edges=n,
                          official_low_delay_rejected=True)
    return checks


def inspect_pins(ref,read,write,addr):
    # The fixture supplies the expected read, write and address independently
    # of the IHP control logic. Check even disabled pins on every transaction.
    return f"""
            if ({{{ref}.A_BIST_EN,{ref}.A_BIST_CLK,{ref}.A_BIST_MEN,{ref}.A_BIST_REN,
                {ref}.A_BIST_WEN,{ref}.A_BIST_BM,{ref}.A_BIST_DIN,{ref}.A_BIST_ADDR}}!=='0 ||
                {ref}.A_BM!=='1 || {ref}.A_DLY!==1'b1)
                $fatal(1,"IHP static pins {ref}");
            if ({{{ref}.A_MEN,{ref}.A_REN,{ref}.A_WEN}}!=={{({read}) || ({write}),({read}),({write})}})
                $fatal(1,"IHP command {ref} at %0t",$time);
            if (({read} || {write}) && {ref}.A_ADDR!==({addr}))
                $fatal(1,"IHP address {ref}");
"""


def weight_test(directory,model):
    checks=''
    for bank in range(2):
        b=f'dut.bank[{bank}]'
        read=f'(rst_n && locked && rd_en && dut.reader=={bank})'
        write=f'(rst_n && w_valid && ready && error==0 && w_slot=={bank})'
        for page in range(2):
            for part in ('wide','narrow'):
                checks+=inspect_pins(f'{b}.page[{page}].{part}',f'({read} && rd_addr[11]=={page})',
                                     f'({write} && w_seq[11]=={page})',
                                     f'{read} ? rd_addr[10:0] : w_seq[10:0]')
        checks+=inspect_pins(b+'.scale_ram',f'({read} && rd_addr[2:0]==0)',
                             f'({write} && w_seq[2:0]==0)',
                             read+" ? {1'b0,rd_addr[11:3]} : {1'b0,w_seq[11:3]}")
    tb=directory/'weights.sv'
    tb.write_text(substitute(WEIGHT_TB,[('ick_weight_store dut','ick_silicon_weight_store dut'),
            ('if (lock_match!==hit',checks+'            if (lock_match!==hit')]))
    log=icarus(directory,model,WEIGHT_TB.stem,[WEIGHTS,tb])
    (directory/'weights.log').write_text(log)
    fields=('cycles commits grants weight_reads scale_reads held_output_cycles '
            'concurrent_read_write_cycles blocked_fill_cycles reads_after_fault fault_cases').split()
    row,=[s for s in log.splitlines() if s.startswith('PASS ')]
    counts=dict(zip(fields,map(int,row.split()[1:]),strict=True))
    cases=Counter(int(s.split()[1]) for s in log.splitlines() if s.startswith('FAULT '))
    prior=json.loads((OUT/'weight_store.json').read_text())['simulation']['coverage']
    if counts!=prior or [cases[i] for i in range(1,8)]!=[2,2,1,8,1,1,1]:
        raise ValueError('incomplete W regression')
    return dict(**counts,pin_checked_macros=10,harness_sha256=digest(tb))


def activation_test(directory,model,fixture):
    from .compact_store import lines
    _,_,a,t,_=load(fixture)
    (directory/'a.hex').write_text(''.join(lines(a,t)))
    checks=''
    taps=''
    for i in range(16):
        ref=f'dut.code[{i}].u'
        taps+=f'    assign ce[{i}]={ref}.A_MEN; assign we[{i}]={ref}.A_WEN;\n'
        checks+=inspect_pins(ref,'read_req','write_req','index[7:0]')
    for i in range(4):
        ref=f'dut.scale[{i}].u'
        if i==0:
            taps+=f'    assign se={ref}.A_MEN; assign sw={ref}.A_WEN;\n'
        checks+=inspect_pins(ref,'(read_req && index[2:0]==0)','(write_req && index[2:0]==0)',
                             "{3'b000,index[7:3]}")
    tb=directory/'activations.sv'
    tb.write_text(substitute(ACT_TB,[('ick_compact_store #(.NARROW(NARROW)) dut','ick_silicon_compact_store dut'),
            ('parameter bit NARROW=0','parameter bit NARROW=1'),('WIDTH=NARROW ? 64 : 8','WIDTH=16'),
            ('`include "monitor.vh"',taps),('            enabled=0;',checks+'            enabled=0;')]))
    log=icarus(directory,model,ACT_TB.stem,[ACTIVATIONS,tb],['-DICK_ARRAY_MACROS'])
    (directory/'activations.log').write_text(log)
    row,=[s for s in log.splitlines() if s.startswith('RESULT ')]
    values=list(map(int,row.split()[1:]))
    if values!=[22886,16384,1024,22626,16,16*16384,16*1024,2048,128,0,0]:
        raise ValueError('incomplete A regression')
    return dict(cycles=values[0],checked_outputs=values[3],fault_cases=values[4],
                profile_reads=values[1],profile_writes=values[2],
                code_macro_reads=values[5],code_macro_writes=values[6],
                scale_macro_reads=values[7]*4,scale_macro_writes=values[8]*4,
                pin_checked_macros=20,harness_sha256=digest(tb))


def cross(directory,model,fixture):
    data=load(fixture)
    packets(directory,data)
    tb=directory/'array_tb.sv'
    text=substitute(EDGE,[('ick_edge_array #(.NARROW(NARROW),','ick_silicon_array #('),
                          ('parameter bit NARROW=0,GATING=1','parameter bit GATING=1')])
    tb.write_text(text)
    log=icarus(directory,model,'edge_tb',[*FILES,tb],['-DSHORT'])
    (directory/'array.log').write_text(log)
    result=validate('cross',log,(directory/'observed.txt').read_text(),data[-1])
    prior=json.loads((OUT/'edge_cross.json').read_text())
    if any(v!=prior[k] for k,v in result.items()) or result['matched']!=640:
        raise ValueError('Icarus replay differs from v0.7')
    return dict(**result,harness_sha256=digest(tb),matches_v07_all_jobs=True)


def inventory(directory,model):
    """Elaborate imported macro port declarations and count instantiated leaves."""
    def names(paths):
        return ' '.join('"'+os.path.relpath(p,directory)+'"' for p in paths)
    flow=['read_verilog -sv -lib -DFUNCTIONAL -DSYNTHESIS '+names(model[1:]),
          'read_verilog -sv '+names(FILES),'hierarchy -check -top ick_silicon_array',
          'proc','opt_clean','check -assert','write_json hierarchy.json']
    (directory/'audit.ys').write_text('\n'.join(flow)+'\n')
    run(['yosys','-ql','audit.log','audit.ys'],directory)
    mods=json.loads((directory/'hierarchy.json').read_bytes())['modules']
    total=Counter()
    paths={}
    counts=Counter()
    def walk(name,prefix):
        total[name]+=1
        parent=mods[name]
        for inst,c in parent['cells'].items():
            tag=prefix+inst
            kind=c['type']
            if kind in MACROS:
                pins=c['connections']
                if tag in paths or set(pins)!=set(mods[kind]['ports']):
                    raise ValueError('missing SRAM terminals')
                paths[tag]=kind
                for pin,bits in pins.items():
                    const=None
                    if pin in ('A_DLY','A_BM'):
                        const='1'
                    if pin.startswith('A_BIST_'):
                        const='0'
                    if const is not None:
                        if set(bits)!={const}: raise ValueError(tag+'/'+pin)
                        counts[pin]+=len(bits)
                for pin in ('A_MEN','A_REN','A_WEN'):
                    if type(pins[pin][0])!=int: raise ValueError('tied SRAM control')
                if pins['A_CLK']!=parent['ports']['clk']['bits']:
                    raise ValueError('wrong clock source')
                if 'scale' in inst:
                    unused=3 if name==ACTIVATIONS.stem else 1
                    if pins['A_ADDR'][-unused:]!=['0']*unused:
                        raise ValueError('unexpected scale address')
            elif kind in mods:
                walk(kind,tag+'/')
            elif not kind.startswith('$'):
                raise ValueError('unknown leaf '+kind)
    walk('ick_silicon_array','')
    expected={}
    for i in range(8):
        for b in range(2):
            root=f'cluster[{i}].lane/store/bank[{b}].'
            expected[root+'scale_ram']='1024x16'
            for p in range(2):
                expected[root+f'page[{p}].wide']='2048x64'
                expected[root+f'page[{p}].narrow']='2048x32'
    for name,n in (('scale',4),('code',16)):
        for i in range(n):
            expected[f'activations/{name}[{i}].u']='256x64'
    leaf={path:'RM_IHPSG13_1P_'+shape+'_c2_bm_bist' for path,shape in expected.items()}
    if (paths!=leaf or Counter(paths.values())!=Counter(MACROS) or total[WEIGHTS.stem]!=8 or
            total[ACTIVATIONS.stem]!=1 or total['ick_edge_split']!=1 or
            total['ick_projection']!=16 or total['ick_edge_gate']!=16):
        raise ValueError('IHP topology drift')
    size=sum(n*int(shape.split('x')[0])*int(shape.split('x')[1])//8 for shape,n in SHAPES.items())
    logical=16*(4096*12+512*2)+256*128+32*32
    if (size,logical)!=(840*1024,817*1024): raise ValueError('capacity')
    return dict(top='ick_silicon_array',macro_count=len(paths),macro_cells=dict(sorted(Counter(paths.values()).items())),
                logical_sram_B=logical,physical_sram_B=size,unused_B=size-logical,
                clock_gates=total['ick_edge_gate'],pe_count=total['ick_projection'],
                static_pin_bits=dict(sorted(counts.items())),all_paths_checked=True)


def lint(directory,model):
    # The unmodified IHP behavioral core leaves its A_DLY pin unused.
    # Waive exactly that declaration. The wrapper checks it in Icarus.
    if 'A_DLY' not in model[0].read_text().splitlines()[48]:
        raise ValueError('changed A_DLY declaration')
    (directory/'model.vlt').write_text('`verilator_config\nlint_off -rule UNUSEDSIGNAL -file "'+
                                      str(model[0])+'" -lines 49\n')
    exe,env=verilator()
    run([exe,'--lint-only','-Wall','-Wno-DECLFILENAME','-DSYNTHESIS','-DFUNCTIONAL',
         '--top-module','ick_silicon_array','model.vlt',*model,*FILES],directory,env)


PINNED={
    CORE:'d0a6258f8e9c93d1d5b1f78c0a1d66f30d28b1ad8037e5e07f53d1a4e3670b12',
    'RM_IHPSG13_1P_2048x64_c2_bm_bist.v':'298a0f8f7e4417b0c2db1c4b6e21351a3d561d6222a6099e70f733c23b4fb179',
    'RM_IHPSG13_1P_2048x32_c2_bm_bist.v':'0d9c824a6fec1c84f0cd0fcf06fbe91e82493bb180657890f4250506f6b56ade',
    'RM_IHPSG13_1P_1024x16_c2_bm_bist.v':'c02a559c25515dc90f7a2266ef4b1eb2dc50d8a779f1853b2ca698fe980acc11',
    'RM_IHPSG13_1P_256x64_c2_bm_bist.v':'20262f659479a070330efc277eaf4fd62e73a7f5b671a238d203f1e4344c20fa',
}


def sources():
    inputs=[*FILES,EDGE,ACT_TB,WEIGHT_TB,MACRO_TB,Path(__file__).resolve(),
            *[ROOT/'rtl'/('ick_'+k+'.sv') for k in ('weight_store','compact_store','edge_array')],
            *[ROOT/'tools'/(k+'.py') for k in ('silicon_rtl_source','edge_bench','edge_common',
                                                'shared_bench','shared_fixtures','compact_store')],
            *[OUT/(k+'.json') for k in ('weight_store','edge_wide','edge_cross','shared_fixtures')]]
    return {str(path.relative_to(ROOT)):digest(path) for path in inputs}


def report(pdk=PDK,fixture=FIXTURE):
    verify()
    start=sources()
    model=models(pdk)
    if {p.name:digest(p) for p in model}!=PINNED:
        raise ValueError('unrecognized IHP model files')
    for sub in ('iverilog','cross','inventory'):
        (BUILD/sub).mkdir(parents=True,exist_ok=True)
    lint(BUILD,model)
    hierarchy=inventory(BUILD/'inventory',model)
    print('checked macro instance paths',hierarchy['macro_count'],flush=True)
    d=BUILD/'iverilog'
    macros=truth_tables(d,model)
    weights=weight_test(d,model)
    activations=activation_test(d,model,fixture)
    print('four-state W and A cycles',weights['cycles'],activations['cycles'],flush=True)
    array=full(BUILD,model,fixture)
    print('Verilator FP32 values',array['matched'],flush=True)
    four_state=cross(BUILD/'cross',model,fixture)
    print('Icarus FP32 values',four_state['matched'],flush=True)
    if start!=sources() or {p.name:digest(p) for p in model}!=PINNED or digest(fixture)!=array['fixture_sha256']:
        raise RuntimeError('source changed during simulation')
    versions={}
    for name,args in [('yosys',['yosys','-V']),('iverilog',['vvp','-V']),
                      ('verilator',[verilator()[0],'--version'])]:
        versions[name]=subprocess.check_output(args,stderr=subprocess.STDOUT,text=True).splitlines()[0]
    return dict(source_sha256=start,model_sha256=PINNED,versions=versions,inventory=hierarchy,
                macros=macros,weights=weights,activations=activations,array=array,cross=four_state,
                model_mode='FUNCTIONAL',bist_enabled_in_array=False,delay_pin=1,signoff=False)


if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--pdk',type=Path,default=PDK)
    ap.add_argument('--real',type=Path,default=FIXTURE)
    args=ap.parse_args()
    write(OUT/'silicon_rtl.json',report(args.pdk.resolve(),args.real.resolve()))
