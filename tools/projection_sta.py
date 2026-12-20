"""Run pre-layout setup and hold screens on the register-mapped netlist."""
import argparse
import json
import re
import os
import subprocess
from hashlib import sha256
from pathlib import Path
from .projection_rtl import ROOT,BUILD,sources_digest
from .projection_synth import LIB_SHA

SDC=ROOT/'constraints/projection.sdc'
TCL=ROOT/'constraints/projection.tcl'


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def parse(log):
    if re.search(r'(?im)^\s*(?:error|warning)\b',log) or not log.strip().endswith('DONE'):
        raise ValueError('timing engine reported errors, warnings, or incomplete run')
    def section(name):
        match=re.search(rf'^{name}_BEGIN\n(.*?)^{name}_END$',log,re.M|re.S)
        if not match:
            raise ValueError(f'missing {name} section')
        return match.group(1).strip()
    if 'PORTS 800 171' not in log.splitlines() or section('CHECK_SETUP'):
        raise ValueError('check timing coverage, I/O counts, and all constraints')
    result={}
    for name,key in [('MAX','setup'),('MIN','hold')]:
        path=section(name)
        slack=re.search(r'^\s*(-?[0-9.]+)\s+slack \((MET|VIOLATED)\)',path,re.M)
        start=re.search(r'^Startpoint: (\S+)',path,re.M)
        end=re.search(r'^Endpoint: (\S+)',path,re.M)
        if not (slack and start and end):
            raise ValueError('missing constrained timing path')
        result[key]=dict(slack_ns=float(slack[1]),met=slack[2]=='MET',start=start[1],end=end[1])
    result['slew_report_empty']=not bool(section('SLEW'))
    tns=re.search(r'^tns (-?[\d.]+)',log,re.M)
    if not tns:
        raise ValueError('missing TNS')
    result['tns_ns']=float(tns[1])
    return result


def timing(lib):
    d=BUILD/'mapped'
    m=json.loads((ROOT/'results/projection_mapped.json').read_text())
    if (digest(lib)!=LIB_SHA or m['rtl_sha256']!=sources_digest()
            or m['netlist_sha256']!=digest(d/'netlist.v')):
        raise ValueError('stale or unverified inputs')
    periods=[]
    for period in (4.0,1.0):
        env=dict(os.environ,HOME=str(d),ICK_PERIOD=str(period),ICK_LIB=str(lib.resolve()),ICK_SDC=str(SDC))
        proc=subprocess.run(['sta','-no_init','-no_splash','-exit',TCL],cwd=d,env=env,
                            text=True,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,timeout=180)
        (d/f'sta-{period:g}ns.log').write_text(proc.stdout)
        proc.check_returncode()
        periods.append(dict(period_ns=period,**parse(proc.stdout)))
    return dict(opensta=subprocess.check_output(['sta','-version'],text=True).strip(),
                netlist_sha256=m['netlist_sha256'],liberty_sha256=LIB_SHA,
                sdc_sha256=digest(SDC),tcl_sha256=digest(TCL),runs=periods,
                conditions='typical only, 1.10 V, 25 C, ideal clock, pin loads, no routed parasitics',
                non_clock_inputs=800,outputs=171,signoff=False)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--lib',type=Path,default=ROOT/'build/pe/deps/verified.lib')
    out=timing(parser.parse_args().lib)
    (ROOT/'results/projection_timing.json').write_text(json.dumps(out,indent=2)+'\n')
    print(out['runs'])
    screen=out['runs'][0]
    if not (screen['setup']['met'] and screen['hold']['met'] and screen['slew_report_empty']):
        raise SystemExit('pre-layout 4 ns screen failed')
