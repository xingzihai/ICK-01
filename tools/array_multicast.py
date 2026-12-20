"""Check a real 1:32 W broadcaster and budget an eight-port prefill fabric."""
import json
import os
import tempfile
from hashlib import sha256
from pathlib import Path
from .array_rtl import BUILD, ROOT, run, verilator
from .array_schedule import Array, HZ, W_BYTES, A_BYTES, EXEC, divup, evaluate, phases, MODEL

RTL=ROOT/'rtl/ick_weight_multicast.sv'
TB=ROOT/'tests/multicast_tb.sv'
STORE=ROOT/'rtl/ick_weight_store.sv'


def check_fabric():
    exe,env=verilator()
    ivl=os.environ.get('IVL_DIR')
    BUILD.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=BUILD) as tmp:
        path=Path(tmp)
        run([exe,'--lint-only','-Wall',RTL],path,env)
        run(['iverilog',*(['-B',ivl] if ivl else []),'-g2012','-s','multicast_tb',
             '-o','sim',STORE,RTL,TB],path)
        output=run(['vvp',*(['-M',ivl] if ivl else []),'sim'],path)
        run(['yosys','-q','-p',f'read_verilog -sv "{RTL}"; synth -top ick_weight_multicast; '
             'check -assert; write_json mapped.json'],path)
        net=json.loads((path/'mapped.json').read_text())['modules']['ick_weight_multicast']
    cases=[]
    for line in output.splitlines():
        if line.startswith('FANOUT '):
            trace,sent,cycles,acks,reads,stalls=map(int,line.split()[1:])
            if (trace!=len(cases) or sent!=4096 or acks!=reads or
                    reads!=sent*(32 if trace<2 else 6)):
                raise RuntimeError('multicast scoreboard failed')
            cases.append(dict(accepted=sent,cycles=cycles,delivered=acks,
                              checked=reads,stalled_cycles=stalls))
    if len(cases)!=3 or cases[0]['cycles']!=16385 or 'RESET_OK' not in output:
        raise RuntimeError('missing traces')
    return dict(cases=cases,generic_logic_cells=len(net['cells']),
                source_sha256={str(p.relative_to(ROOT)):sha256(p.read_bytes()).hexdigest()
                               for p in (RTL,STORE,TB,Path(__file__).resolve())})


def stripe_lines(start,n):
    """Read a row panel from the same 64-cluster decode image without a copy.

    Each stripe begins on a 64 B boundary. Charge partially used lines in
    full, even when a neighboring round could have reused them.
    """
    if start<0 or not 1<=n<=8:
        raise ValueError('bad row panel')
    count=0
    while n:
        lane=start%64
        length=min(n,64-lane)
        count+=divup((lane+length)*98,64)-(lane*98)//64
        start+=length
        n-=length
    return count


def prefill(rows=8,w_cycles=16385,drain_B=256):
    """One specific physical grouping, for 1024 tokens only.

    Eight or fewer broadcasters. Each services 32 windows per row.
    Head reuses one destination per broadcaster. Start with cold slots for
    each phase. W and A issue independently. No output from an uncommitted
    command can be sent downstream. One complete result buffer per cluster.
    """
    if rows not in (2,4,6,8) or w_cycles<1+4*4096 or drain_B<1:
        raise ValueError('unsupported fabric or bandwidth')
    base=evaluate(Array(),detail=True)
    body,head=phases(1024,False)
    total=external=activation=local=rounds=link=peak_lines=0
    phases_log=[]
    for p in [*body,head]:
        is_head=p==head
        repeats=1 if is_head else MODEL.layers
        windows=1 if is_head else 32
        waves=1 if is_head else 4
        cmd=1+waves*EXEC
        # 8x98 B ping-pong records. Allow 4 clocks to stage the first
        # group (each stream touches <=3 lines, 11 x 64 B/clock available).
        # A uses four 1056 B group records every eight clocks.
        w=4+(4097 if is_head else w_cycles)
        a=8+divup(windows,4)*256*waves
        end=next_w=drained=0
        nr=divup(p.tiles,rows)
        for i in range(nr):
            used=min(rows,p.tiles-i*rows)
            lines=stripe_lines(i*rows,used)
            peak_lines=max(peak_lines,lines)
            link+=lines*64*512*repeats
            # Output SRAM read frees the old command before first new write.
            first_output=4107
            issue=max(end+(a if i==0 else 0), next_w+w, drained-first_output)
            end=issue+cmd
            next_w=issue+1
            drained=end+divup(used*windows*waves*512,drain_B)
        phases_log.append(dict(op=p.tensors[0][0],part=p.part,rounds=nr,
                               cycles=drained,repeats=repeats,w_dma_per_round=w,
                               a_dma_per_phase=a,command=cmd))
        total+=drained*repeats
        rounds+=nr*repeats
        external+=p.tiles*W_BYTES*repeats
        local+=p.tiles*W_BYTES*windows*repeats
        activation+=windows*waves*A_BYTES*repeats
    if external!=base['totals']['distinct_weight_B'] or local!=base['totals']['weight_fill_B']:
        raise ValueError('workload mismatch')
    if peak_lines>22:
        raise ValueError('first-record staging over budget')
    io=base['external']['serialized_cycles']
    merge=base['serial_merge_sensitivity'][1]['extra_cycles']
    return dict(rows=rows,clusters=rows*32,rounds=rounds,
                weight_source_B=external,weight_link_B=link,peak_lines_per_stripe=peak_lines,weight_fill_B=local,activation_source_B=activation,
                output_B_per_cycle=drain_B,output_buffer_B=rows*32*2048,
                body_transfer_cycles=w_cycles,projection_and_drain_cycles=total,
                kv_lookup_cycles=io,serial_merge_cycles=merge,
                modeled_ms=(total+io)*1000/HZ,
                modeled_with_serial_merge_ms=(total+io+merge)*1000/HZ,
                stages=phases_log)


def report():
    fabric=check_fabric()
    base=evaluate(Array(),detail=True)
    best=prefill()
    return dict(hz=HZ,rtl=fabric,ideal_source_comparison=dict(
                original_W_B=base['weight_source_B'],replayed_W_B=best['weight_source_B'],
                saved_W_fraction=1-best['weight_source_B']/base['weight_source_B'],
                original_modeled_ms=base['modeled_ms']),
                assumptions=dict(w_ports=8,w_destinations_per_port=32,w_receivers_per_cycle_per_port=8,
                                 w_first_record_cycles=4,w_record_buffers_B=8*98*2,w_line_staging_B=22*64,
                                 a_ports=4,a_fanout=8,a_record_buffers_B=4*1056*2,
                                 body_prefetch_slack=4*EXEC-(4+fabric['cases'][0]['cycles']),
                                 independent_sources=True,phase_barriers=True),
                default=best,smaller=[prefill(i) for i in (2,4,6)],
                stressed_transfer=prefill(w_cycles=fabric['cases'][1]['cycles']),
                narrow_drain=prefill(drain_B=16),
                includes_attention_math=False,full_array_simulated=False)


if __name__=='__main__':
    result=report()
    (ROOT/'results/array_multicast.json').write_text(json.dumps(result,indent=2)+'\n')
    print(result['ideal_source_comparison'],result['default']['modeled_ms'],
          result['stressed_transfer']['modeled_ms'])
