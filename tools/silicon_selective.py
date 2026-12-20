"""Optional prefix-enabled SG13G2 activation reader, separate from the main array."""
import argparse
import json
from pathlib import Path

from . import silicon_rtl as base
from .shared_common import ROOT, OUT, digest, run, verilator, write

BUILD=base.BUILD.parent/'selective'
STORE=ROOT/'rtl/ick_silicon_selective_store.sv'
TB=ROOT/'tests/silicon_selective_tb.sv'
SELECT="""
    // The request uses the committed count, never a changing input bus.
    wire [2:0] stored_last = tag[2:0]-3'd1;
    wire [7:0] stored_mask = 8'hff >> (~stored_last);
    wire [1023:0] raw_data;
    wire [255:0] raw_scale;
    // Two independent response masks. A write, reset, or blocked read must
    // not reinterpret a held response. Before the first read DOUT is unknown.
    reg [7:0] data_keep,scale_keep;
    always @(posedge clk) begin
        if (rd) data_keep <= stored_mask;
        if (scale_rd) scale_keep <= stored_mask;
    end
    generate for (i=0;i<8;i=i+1) begin: keep
        assign rd_data[128*i+:128] = data_keep[i] ? raw_data[128*i+:128] : 128'd0;
        assign rd_scale[32*i+:32] = scale_keep[i] ? raw_scale[32*i+:32] : 32'h3f800000;
    end endgenerate
"""


def generate():
    src=base.substitute(base.ACTIVATIONS,[
        ('tools.silicon_rtl_source','tools.silicon_selective'),
        ('module ick_silicon_compact_store(', 'module ick_silicon_selective_store('),
        ('    generate for (i=0;i<16;i=i+1) begin: code',
         SELECT+'    generate for (i=0;i<16;i=i+1) begin: code\n        wire read_code = rd && stored_mask[i/2];'),
        ('    generate for (i=0;i<4;i=i+1) begin: scale',
         '    generate for (i=0;i<4;i=i+1) begin: scale\n        wire read_scale = scale_rd && stored_mask[2*i];'),
        ('.A_MEN(rd || wr), .A_REN(rd)', '.A_MEN(read_code || wr), .A_REN(read_code)'),
        ('.A_MEN(scale_rd || scale_wr), .A_REN(scale_rd)',
         '.A_MEN(read_scale || scale_wr), .A_REN(read_scale)'),
        ('.A_DOUT(rd_data[', '.A_DOUT(raw_data['),('.A_DOUT(rd_scale[', '.A_DOUT(raw_scale[')])
    return src


def replay(directory,model,real):
    prefix=directory/'array.sv'
    prefix.write_text(base.substitute(base.FILES[-1],[('ick_silicon_compact_store activations(',
                                                      'ick_silicon_selective_store activations(')]))
    files=[STORE if f==base.ACTIVATIONS else prefix if f==base.FILES[-1] else f for f in base.FILES]
    data=base.load(real)
    base.packets(directory,data)
    tb=directory/'array_tb.sv'
    tb.write_text(base.substitute(base.EDGE,[('ick_edge_array #(.NARROW(NARROW),','ick_silicon_array #('),
                                            ('parameter bit NARROW=0,GATING=1','parameter bit GATING=1')]))
    base.lint(directory,model)
    exe,env=verilator()
    flags=['-DFUNCTIONAL','-DSYNTHESIS']
    run([exe,'--lint-only','-Wall','-Wno-DECLFILENAME',*flags,'--top-module','ick_silicon_array',
         'model.vlt',*model,*files],directory,env)
    run([exe,'--binary','--timing','-j','2',*flags,'--top-module','edge_tb',
         *model,*files,tb],directory,env,timeout=1200)
    log=run([directory/'obj_dir/Vedge_tb'],directory,env,timeout=720)
    (directory/'full.log').write_text(log)
    result=base.validate('wide',log,(directory/'observed.txt').read_text(),data[-1])
    prior=json.loads((OUT/'silicon_rtl.json').read_text())['array']
    if any(v!=prior[k] for k,v in result.items()):
        raise ValueError('selective replay differs from primary SRAM implementation')
    return dict(**result,matches_main_array=True,top_view_sha256=digest(prefix),tb_sha256=digest(tb))


def compare(directory,model,real):
    from .compact_store import lines
    _,_,a,t,_=base.load(real)
    (directory/'a.hex').write_text(''.join(lines(a,t)))
    log=base.icarus(directory,model,TB.stem,[base.ACTIVATIONS,STORE,TB])
    (directory/'store.log').write_text(log)
    fields=('tokens reads scale_reads code_macro_reads scale_macro_reads '
            'code_macro_writes scale_macro_writes').split()
    cases=[dict(zip(fields,map(int,s.split()[1:]),strict=True)) for s in log.splitlines()
           if s.startswith('COUNT ')]
    last,=[s for s in log.splitlines() if s.startswith('PASSED ')]
    names='cycles checked_reads stalls collisions first_nonhead_reads resets'.split()
    coverage=dict(zip(names,map(int,last.split()[1:]),strict=True))
    return cases,coverage


def source_hashes():
    paths=[*base.FILES,STORE,TB,base.EDGE,Path(__file__).resolve(),ROOT/'tools/silicon_rtl.py',
           ROOT/'tools/compact_store.py',ROOT/'tools/edge_bench.py',ROOT/'tools/shared_bench.py',
           OUT/'silicon_rtl.json']
    return {str(p.relative_to(ROOT)):digest(p) for p in paths}


def verify_selective(r):
    prior=json.loads((OUT/'silicon_rtl.json').read_text())
    if (r['source_sha256']!=source_hashes() or r['model_sha256']!=base.PINNED or
            r['model_sha256']!=prior['model_sha256'] or STORE.read_text()!=generate() or
            r['included_in_main_area'] or r['measured_energy'] or r['signoff'] or
            r['fixture_sha256']!=prior['array']['fixture_sha256']):
        raise ValueError('stale selective simulation')
    if len(r['cases'])!=8: raise ValueError('incomplete prefix sweep')
    for n,c in enumerate(r['cases'],1):
        expected=dict(tokens=n,reads=4096,scale_reads=512,code_macro_reads=4096*2*n,
                      scale_macro_reads=512*((n+1)//2),code_macro_writes=16*256,scale_macro_writes=32*4)
        if c!=expected: raise ValueError('macro activity mismatch')
    expected=dict(cycles=39771,checked_reads=32779,stalls=4129,collisions=16340,
                  first_nonhead_reads=8,resets=5)
    if r['coverage']!=expected:
        raise ValueError('incomplete four-state test')
    arr=r['array']
    if not arr['matches_main_array'] or any(arr[key]!=prior['array'][key] for key in
            ('jobs','matched','trace_sha256','main_sha256','recovered')):
        raise ValueError('full-array replay mismatch')
    return True


def report(pdk=base.PDK,real=base.FIXTURE):
    base.verify()
    if STORE.read_text()!=generate(): raise ValueError('stale optional RTL')
    src=source_hashes()
    model=base.models(pdk)
    if {p.name:digest(p) for p in model}!=base.PINNED: raise ValueError('unrecognized IHP models')
    d=BUILD/'icarus'
    d.mkdir(parents=True,exist_ok=True)
    cases,coverage=compare(d,model,real)
    print('four-state coverage',coverage,flush=True)
    array=replay(BUILD,model,real)
    print('FP32 matches',array['matched'],flush=True)
    result=dict(source_sha256=src,model_sha256={p.name:digest(p) for p in model},
                fixture_sha256=digest(real),coverage=coverage,cases=cases,array=array,
                included_in_main_area=False,measured_energy=False,signoff=False)
    verify_selective(result)
    return result


if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--pdk',type=Path,default=base.PDK)
    ap.add_argument('--real',type=Path,default=base.FIXTURE)
    ap.add_argument('--regenerate',action='store_true')
    args=ap.parse_args()
    if args.regenerate:
        STORE.write_text(generate())
    write(OUT/'silicon_selective.json',report(args.pdk.resolve(),args.real.resolve()))
