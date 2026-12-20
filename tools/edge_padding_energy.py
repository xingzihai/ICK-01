"""Pre-placement incremental energy of A-data and A-scale hold-delay chains."""
from argparse import ArgumentParser
from collections import Counter
from functools import lru_cache
from hashlib import sha256
import json
from math import isclose
from pathlib import Path
import re
from tempfile import TemporaryDirectory
import numpy as np

from .edge_boundary import DELAYS, CELL, add_padding
from .shared_common import ROOT, OUT, digest, write
from .shared_power import (LIB, LIB_SHA, MEMDIR, FIXTURE, VOLTAGE, PERIOD_NS,
                           _checked, _section, _value, _macro)
from .isolation_energy import _arc

MAP = ROOT/'build/compact/store/wide/mapped.json'
INPUT = ROOT/'constraints/edge_store.tcl'
WIDTHS = {'a_data':1024,'a_scale':256}
WIRES = (0.,1.,5.)
POLICIES = ('packet_zero','hold_scale','random_unused_scale')
EXEC = 4123
FILL = 256
OVERLAP_WAIT = 4096-FILL  # first testbench fill also streams the W tile
CV = .5*VOLTAGE**2


def _require(ok,why):
    if not ok:
        raise ValueError(why)


def _same(x,y):
    _require(isclose(x,y,abs_tol=1e-10,rel_tol=1e-9),'padding accounting mismatch')


def _read(name):
    return json.loads((OUT/f'{name}.json').read_text())


def _refs():
    files = [INPUT,ROOT/'rtl/ick_compact_store.sv',ROOT/'tests/edge_tb.sv']
    files += [ROOT/'tools'/f'{s}.py' for s in ('edge_padding_energy','edge_boundary',
              'shared_power','shared_relay','isolation_energy','shared_bench','shared_map')]
    files += [OUT/f'{s}.json' for s in ('compact_store','shared_fixtures')]
    return {str(f.relative_to(ROOT)):digest(f) for f in files}


def _mapping():
    wide, = [x for x in _read('compact_store')['cases'] if x['layout']=='wide']
    return wide['mapped_sha256']


def _fanout(src,memdir):
    """Resolve endpoint loads before adding any padding. All existing pins cancel in net CV²."""
    chip = json.loads(MAP.read_text())['modules']['ick_compact_store']
    macro = _macro(memdir,'scale')
    @lru_cache(None)
    def cap(cell,pin):
        if cell==macro['name']:
            _require(pin=='wd_in','unexpected macro connection')
            return macro['input_fF'][pin]
        obj = _section(_section(src,'cell',cell),'pin',pin)
        _require(re.search(r'direction\s*:\s*input',obj),'unexpected endpoint direction')
        return _value(obj,'capacitance')
    fan = Counter()
    widths = {p:len(chip['ports'][p]['bits']) for p in DELAYS}
    raw = [b for p in WIDTHS for b in chip['ports'][p]['bits']]
    bits = set(raw)
    _require(len(bits)==1280 and all(widths[p]==n for p,n in WIDTHS.items()),'unexpected input bus')
    for cell in chip['cells'].values():
        for pin,conn in cell['connections'].items():
            for bit in conn:
                if bit in bits:
                    fan[bit] += cap(cell['type'],pin)
    _require(set(fan)==bits and min(fan.values())>0,'missing sink')
    return [fan[b] for b in raw],widths,macro['sha256']


def chain(arc,depth,edge,slew,cin,sink,wire):
    """A chain adds 'depth' new input loads. The final pre-existing load affects only LUTs."""
    _require(depth>0 and sink>0 and wire>=0 and cin>0,'invalid chain')
    delay = internal = 0.
    for n in range(depth):
        out = (sink if n==depth-1 else cin)+wire
        d,slew,e = arc(slew,out,edge)
        delay += d
        internal += e
    return internal,depth*cin*CV,depth*wire*CV,delay


def _load_inputs(real):
    base = _read('shared_fixtures')
    h = digest(real)
    _require(h in (base['npz_sha256'],base['array_npz_sha256']),'unknown input fixture')
    with np.load(real,allow_pickle=False) as x:
        a,t = (x[k] if h==base['npz_sha256'] else x[k][0] for k in ('a','t'))
    for v,key in ((a,'activation_sha256'),(t,'scale_fp32_sha256')):
        _require(sha256(v.tobytes()).hexdigest()==base[key],'different input layer')
    codes = a.reshape(4,8,32,8,16).transpose(0,2,3,1,4).reshape(1024,128).view('u1')
    scales = t.reshape(4,8,32).transpose(0,2,1).copy().view('u1').reshape(128,32)
    held = np.hstack([codes,scales.repeat(8,axis=0)])
    stimulus = ''.join(r.tobytes()[::-1].hex()+'\n' for r in held)
    _require(sha256(stimulus.encode()).hexdigest()==_read('compact_store')['stimulus_sha256'],
             'fill order differs from compact-store replay')
    return np.unpackbits(held,axis=1,bitorder='little'),h


def transitions(bits,previous):
    """Expected rise/fall counts for independent random bits or deterministic zero/one."""
    _require(np.all((bits>=0)&(bits<=1)) and np.all((previous>=0)&(previous<=1)),
             'invalid bit probabilities')
    before = np.vstack((previous,bits[:-1]))
    return np.array([((1-before)*bits).sum(axis=0),(before*(1-bits)).sum(axis=0)])


def _windows(held,policy):
    bits = held.astype(float)
    if policy!='hold_scale':
        bits[np.arange(len(bits))%8!=0,1024:] = 0. if policy=='packet_zero' else .5
    # Cold launch from a zeroed producer. Each fill begins after a held command.
    previous = np.zeros(1280)
    for wave in bits.reshape(4,FILL,1280):
        yield transitions(wave,previous),wave.sum(),wave[-1].sum()
        previous = wave[-1]


def _leak(ones,cycles,leaks):
    n = sum(WIDTHS.values())*cycles
    return DELAYS['a_data']*((n-ones)*leaks['low']+ones*leaks['high'])*PERIOD_NS*1e-9


def _profile(tables,held,policy,leaks):
    rows = []
    for i,(edges,ones,last) in enumerate(_windows(held,policy)):
        seg = []
        for name,group in (('a_data',slice(0,1024)),('a_scale',slice(1024,None))):
            live = edges[:,group]
            internal,pins,wires = np.einsum('ek,ekv->v',live,tables[:,group,:3])*1e-6
            seg.append(dict(port=name,rise=live[0].sum(),fall=live[1].sum(),
                            internal_nJ=internal,pin_nJ=pins,wire_nJ=wires))
        dynamic = sum(r[k] for r in seg for k in ('internal_nJ','pin_nJ','wire_nJ'))
        fill_leak = _leak(ones,FILL,leaks)
        hold_leak = _leak(last,1,leaks)
        rows.append(dict(wave=i,ports=seg,fill_dynamic_nJ=dynamic,ones_bit_cycles=ones,
                         final_ones=last,fill_leak_nJ=fill_leak,hold_leak_per_cycle_nJ=hold_leak,
                         total_with_quiet_execution_nJ=dynamic+fill_leak+EXEC*hold_leak,
                         first_w_wait_leak_nJ=OVERLAP_WAIT*hold_leak if i==0 else 0.))
    return rows


def _scenario(held,leaf,wire,arc,cin,leaks,slew):
    @lru_cache(None)
    def per_bit(load,edge):
        return chain(arc,DELAYS['a_data'],edge,slew,cin,load,wire)
    tables = np.array([[per_bit(load,edge) for load in leaf] for edge in ('rise','fall')])
    # Entering/exiting a random stream can add a boundary event. These rates describe
    # its stationary interior, with rise and fall equally likely.
    toggle = tables[:,:,:3].sum()*.5*1e-6
    return dict(extra_wire_fF_per_output=wire,min_delay_ns=tables[:,:,3].min(),
                max_delay_ns=tables[:,:,3].max(),random_idle_dynamic_per_cycle_nJ=toggle*.5,
                alternate_idle_dynamic_per_cycle_nJ=toggle,
                profiles={p:_profile(tables,held,p,leaks) for p in POLICIES})


def _input_slew():
    val, = re.findall(r'(?m)^set_input_transition\s+([\d.]+)\s+\$inputs\s*$',INPUT.read_text())
    return float(val)


def analyze(lib,memdir,real):
    refs = _refs()
    _require(CELL=='CLKBUF_X1' and DELAYS['a_data']==DELAYS['a_scale']==16,
             'delay-chain architecture changed')
    _require(digest(MAP)==_mapping(),'wrong pre-padding map')
    # Run the actual transformation and its contraction check on a private copy.
    with TemporaryDirectory() as folder:
        _,pad = add_padding(MAP,Path(folder),lib)
    src = _checked(lib,LIB_SHA)
    leaf,widths,ram_sha = _fanout(src,memdir)
    cell = _section(src,'cell',CELL)
    cin = _value(_section(cell,'pin','A'),'capacitance')
    out = _section(cell,'pin','Z')
    _require(re.search(r'function\s*:\s*"A"',out),'negative or gated arc')
    arc = _arc(out,'A')
    states = {re.search(r'when\s*:\s*"([^"]+)"',s)[1]:_value(s,'value')
              for s in re.split(r'\bleakage_power\s*\(\s*\)\s*{',cell)[1:]}
    leaks = dict(low=states['!A'],high=states['A'],average=_value(cell,'cell_leakage_power'))
    slew = _input_slew()
    held,fixture = _load_inputs(real)
    count = sum(WIDTHS[p]*DELAYS[p] for p in WIDTHS)
    area = _value(cell,'area')
    cases = [_scenario(held,leaf,w,arc,cin,leaks,slew) for w in WIRES]
    _require(refs==_refs(),'model changed during analysis')
    return dict(source_sha256=refs,lib_sha256=LIB_SHA,macro_sha256=ram_sha,fixture_sha256=fixture,
                mapped_sha256=digest(MAP),transform=pad,port_widths=widths,
                modeled_count=count,modeled_area_um2=count*area,unit_area_um2=area,
                cell_leak_nW=leaks,modeled_leak_uW={k:v*count*.001 for k,v in leaks.items()},
                input_pin_fF=cin,terminal_min_fF=min(leaf),terminal_max_fF=max(leaf),
                input_slew_ns=slew,period_ns=PERIOD_NS,voltage_V=VOLTAGE,
                fill_cycles=FILL,execute_cycles=EXEC,layer=0,tokens_per_wave=8,
                scenarios=cases,stage='insertion',initial_w_wait_cycles=OVERLAP_WAIT,
                postroute=False,includes_control=False,signoff=False)


def verify_padding_energy(report):
    """Validate evidence without a generated netlist, model, Liberty, or EDA installation."""
    r = report
    refs = _refs()
    fixtures = _read('shared_fixtures')
    macro = _read('compact_store')['macro_sha256']['fakeram45_128x256']
    _require(r['source_sha256']==refs and r['lib_sha256']==LIB_SHA and
             r['fixture_sha256'] in (fixtures['array_npz_sha256'],fixtures['npz_sha256']) and
             r['macro_sha256']==macro and r['mapped_sha256']==_mapping(),
             'stale padding model or source')
    pad = r['transform']
    _require(pad['depths']==DELAYS and pad['identity']==CELL=='CLKBUF_X1' and
             pad['script_sha256']==refs['tools/edge_boundary.py'] and
             pad['count']==sum(r['port_widths'][p]*v for p,v in DELAYS.items())==21840 and
             DELAYS['a_data']==DELAYS['a_scale']==16 and
             all(r['port_widths'][p]==w for p,w in WIDTHS.items()) and
             r['modeled_count']==16*sum(WIDTHS.values())==20480,'wrong insertion budget')
    _require(r['period_ns']==PERIOD_NS and r['voltage_V']==VOLTAGE and
             r['fill_cycles']==FILL and r['execute_cycles']==EXEC and
             r['initial_w_wait_cycles']==OVERLAP_WAIT and r['input_slew_ns']==_input_slew() and
             r['layer']==0 and r['tokens_per_wave']==8 and r['stage']=='insertion' and
             not r['postroute'] and not r['includes_control'] and not r['signoff'],
             'scope or corner changed')
    _same(pad['area_um2'],r['unit_area_um2']*pad['count'])
    _same(r['modeled_area_um2'],r['unit_area_um2']*r['modeled_count'])
    leaks = r['cell_leak_nW']
    _same(leaks['average'],.5*(leaks['high']+leaks['low']))
    for k in ('average','low','high'):
        _same(r['modeled_leak_uW'][k],r['modeled_count']*leaks[k]*.001)
    _require(0<r['terminal_min_fF']<=r['terminal_max_fF'] and
             [c['extra_wire_fF_per_output'] for c in r['scenarios']]==list(WIRES),'wrong loads')
    for c in r['scenarios']:
        wire = c['extra_wire_fF_per_output']
        _same(c['alternate_idle_dynamic_per_cycle_nJ'],2*c['random_idle_dynamic_per_cycle_nJ'])
        _require(c['random_idle_dynamic_per_cycle_nJ']>0 and 0<c['min_delay_ns']<=c['max_delay_ns']
                 and set(c['profiles'])==set(POLICIES),'invalid characterization')
        for name,rows in c['profiles'].items():
            previous = 0.
            for i,row in zip(range(4),rows,strict=True):
                _require(row['wave']==i and [p['port'] for p in row['ports']]==list(WIDTHS),
                         'unexpected ports or wave')
                _same(row['fill_leak_nJ'],_leak(row['ones_bit_cycles'],FILL,leaks))
                _same(row['hold_leak_per_cycle_nJ'],_leak(row['final_ones'],1,leaks))
                _same(row['first_w_wait_leak_nJ'],(0 if i else OVERLAP_WAIT)*
                      row['hold_leak_per_cycle_nJ'])
                dynamic = 0.
                for port in row['ports']:
                    key = port['port']
                    count = port['rise']+port['fall']
                    _require(0<count<=WIDTHS[key]*FILL and min(port['rise'],port['fall'])>=0
                             and port['internal_nJ']>0,'bad directed transition count')
                    if key=='a_scale' and name=='packet_zero':
                        _same(port['rise'],port['fall'])
                    previous += port['rise']-port['fall']
                    _same(port['pin_nJ'],count*DELAYS[key]*r['input_pin_fF']*CV*1e-6)
                    _same(port['wire_nJ'],count*DELAYS[key]*wire*CV*1e-6)
                    dynamic += port['pin_nJ']+port['wire_nJ']+port['internal_nJ']
                _same(previous,row['final_ones'])
                _same(dynamic,row['fill_dynamic_nJ'])
                _same(row['total_with_quiet_execution_nJ'],dynamic+row['fill_leak_nJ']+
                      EXEC*row['hold_leak_per_cycle_nJ'])
    return True


if __name__=='__main__':
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--lib',type=Path,default=LIB)
    parser.add_argument('--memdir',type=Path,default=MEMDIR)
    parser.add_argument('--real',type=Path,default=FIXTURE)
    parser.add_argument('--verify',action='store_true')
    args = parser.parse_args()
    data = _read('edge_padding_energy') if args.verify else analyze(args.lib,args.memdir,args.real)
    verify_padding_energy(data)
    if not args.verify:
        write(OUT/'edge_padding_energy.json',data)
    print('Verified 20,480 inserted A delay buffers across four fills and three scale policies.')
