"""Source identity and simulation of the 8-token resident cluster."""
import json
import os
from hashlib import sha256
from .projection_rtl import FILES as PFILES, ROOT, run, verilator

FILES = PFILES+[ROOT/f'rtl/{f}.sv' for f in
                ('array_sram','ick_weight_store','ick_activation_store','ick_array')]
BUILD = ROOT/'build/array'
TB = ROOT/'tests/array_tb.sv'


def rtl_digest():
    return sha256(b''.join(f.read_bytes() for f in FILES)).hexdigest()


def simulate(folder,engine,macro,short,lib=None):
    defs = (['-DICK_ARRAY_MACROS'] if macro else []) + (['-DSHORT'] if short else [])
    if engine in ('iverilog','gate'):
        sources=FILES
        if engine=='gate':
            from .projection_synth import LIB_SHA
            net=BUILD/'buffered/netlist.v'
            report=json.loads((ROOT/'results/array_buffered.json').read_text())
            if (report['rtl_sha256']!=rtl_digest() or report['netlist_sha256']!=sha256(net.read_bytes()).hexdigest()
                    or sha256(lib.read_bytes()).hexdigest()!=LIB_SHA):
                raise ValueError('stale or incompatible gate inputs')
            defs.append('-DGATE')
            run(['yosys','-q','-p',f'read_liberty -ignore_miss_func -ignore_miss_dir "{lib.resolve()}"; '
                 'write_verilog -noattr cells.v'],folder)
            # Split-bit aliases in the flattened Verilog make whole-vector
            # dependencies look cyclic. STA and Yosys check are separate.
            exe,env=verilator()
            run([exe,'--binary','--timing','--timescale','1ns/1ps','-Wno-UNOPTFLAT',
                 '--output-split','10000','-j','5','--top-module','array_tb',*defs,
                 'cells.v',ROOT/'rtl/array_sram.sv',net,TB],folder,env,timeout=480)
            return run([folder/'obj_dir/Varray_tb'],folder,env)
        ivl=os.environ.get('IVL_DIR')
        run(['iverilog',*(['-B',ivl] if ivl else []),'-g2012',*defs,'-s','array_tb',
             '-o','sim',*sources,TB],folder)
        return run(['vvp',*(['-M',ivl] if ivl else []),'sim'],folder,timeout=1200)
    exe,env=verilator()
    run([exe,'--lint-only','-Wall','-Wno-DECLFILENAME',*defs,'--top-module','ick_array',*FILES],folder,env)
    run([exe,'--binary','--timing','-j','4','--top-module','array_tb',*defs,*FILES,TB],folder,env)
    return run([folder/'obj_dir/Varray_tb'],folder,env)
