"""Shared tool configuration for the projection regressions."""
import os
import shutil
import subprocess
from pathlib import Path
from hashlib import sha256
from .pe_bench import ROOT

BUILD=ROOT/'build/projection'
FILES=[ROOT/'rtl'/f'{name}.sv' for name in
       ('w4a8_group','pe04','ick_dot_scale','ick_fmul','ick_fadd','ick_reduce','ick_projection')]


def sources_digest():
    return sha256(b''.join(p.read_bytes() for p in FILES)).hexdigest()


def run(args,folder,env=None,timeout=360):
    result=subprocess.run(args,cwd=folder,env=env,text=True,capture_output=True,timeout=timeout)
    if result.returncode:
        raise RuntimeError(f'{args[0]} returned {result.returncode}\n'+(result.stdout+result.stderr)[-4000:])
    return result.stdout


def verilator():
    env=os.environ.copy()
    location=shutil.which('verilator_bin')
    if location:
        root=Path(location).resolve().parents[1]/'share/verilator'
        if (root/'include/verilated.mk').exists():
            env['VERILATOR_ROOT']=str(root)
            return location,env
    return 'verilator',env


def simulate(path,tb,n,sim):
    sources=FILES
    if sim=='gate':
        net=BUILD/'mapped'
        if (net/'sources.sha256').read_text().strip()!=sources_digest():
            raise RuntimeError('mapped design is stale, rerun make projection-map')
        sources=[net/'cells.v',net/'netlist.v']
    if sim in ('iverilog','gate'):
        ivl=os.environ.get('IVL_DIR')
        run(['iverilog',*(['-B',ivl] if ivl else []),'-g2012',f'-DN_CASES={n}',
             '-s',tb.stem,'-o','sim',*sources,tb],path)
        return run(['vvp',*(['-M',ivl] if ivl else []),'sim'],path,timeout=600)
    exe,env=verilator()
    run([exe,'--lint-only','-Wall','-Wno-DECLFILENAME','--top-module','ick_projection',*sources],path,env)
    run([exe,'--binary','--timing','-j','4','--top-module',tb.stem,
         f'-DN_CASES={n}',*sources,tb],path,env)
    return run([path/'obj_dir'/f'V{tb.stem}'],path,env)
