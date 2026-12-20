"""Measured activation activity and single-corner Liberty sensitivities for ICK-01."""
from argparse import ArgumentParser
from bisect import bisect_right
from dataclasses import dataclass
from hashlib import sha256
import json
from math import isfinite
from pathlib import Path
import re

import numpy as np

from .array_map import MACROS
from .array_rtl import ROOT
from .projection_synth import LIB_SHA

LIB = ROOT/'build/pe/deps/verified.lib'
MEMDIR = ROOT/'build/array/lib'
FIXTURE = ROOT/'build/array/real.npz'
NAMES = {'code':'fakeram45_1024x32', 'scale':'fakeram45_128x256'}
VOLTAGE = 1.1
PERIOD_NS = 4.0


def _checked(path, expected):
    raw = Path(path).read_bytes()
    if sha256(raw).hexdigest() != expected:
        raise ValueError(f'unrecognized library {path}')
    src = raw.decode()
    for pattern in (r'time_unit\s*:\s*"1ns"', r'leakage_power_unit\s*:\s*"1nw"',
                    r'voltage_unit\s*:\s*"1v"', r'capacitive_load_unit\s*\(1,ff\)',
                    r'nom_voltage\s*:\s*1\.10*\s*;'):
        if not re.search(pattern, src, re.I):
            raise ValueError('incompatible Liberty units or corner')
    return src


def _section(src, key, name):
    match = re.search(r'\b'+key+r'\s*\(\s*'+name+r'\s*\)\s*{', src)
    if not match:
        raise ValueError(f'missing section {key} {name}')
    pos = match.end()
    depth = 1
    for m in re.finditer(r'[{}]', src[pos:]):
        depth += 1 if m[0]=='{' else -1
        if depth == 0:
            return src[pos:pos+m.start()]
    raise ValueError('unterminated Liberty group')


def _value(src, name):
    v = re.search(r'\b'+name+r'\s*:\s*([.0-9eE+-]+)\s*;', src)
    if not v:
        raise ValueError(f'missing Liberty property {name}')
    return float(v[1])


def _numbers(src, key):
    m = re.search(r'\b'+key+r'\s*\(([^)]*)\)',src)
    if not m:
        raise ValueError(f'missing Liberty array {key}')
    return tuple(float(x) for x in re.findall(r'-?\d+(?:\.\d*)?(?:[eE][-+]?\d+)?', m[1]))


def _coord(axis, x):
    if not isfinite(x) or x < axis[0] or x > axis[-1]:
        raise ValueError(f'lookup outside characterized range {x} in {axis[0]}..{axis[-1]}')
    i = min(bisect_right(axis,x)-1, len(axis)-2)
    return i, (x-axis[i])/(axis[i+1]-axis[i])


@dataclass(frozen=True)
class Buffer:
    cin_fF: float
    max_load_fF: float
    area_um2: float
    leak_nW: float
    slew_ns: tuple
    load_fF: tuple
    tables: dict

    def lookup(self, slew_ns, load_fF, edge='rise'):
        """Return delay (ns), 30–70% output slew (ns), internal transition energy (fJ)."""
        if edge not in ('rise','fall'):
            raise ValueError('expected rise or fall')
        i, s = _coord(self.slew_ns, slew_ns)
        j, c = _coord(self.load_fF, load_fF)
        pitch = len(self.load_fF)
        k = i*pitch+j
        def interpolate(t):
            return ((1-s)*((1-c)*t[k]+c*t[k+1])
                    +s*((1-c)*t[k+pitch]+c*t[k+pitch+1]))
        return tuple(interpolate(t) for t in self.tables[edge])


def load_buffers(lib=LIB):
    """Read the locked six Nangate positive-unate buffers. No extrapolation."""
    src = _checked(lib,LIB_SHA)
    out = {}
    for strength in (1,2,4,8,16,32):
        name = f'BUF_X{strength}'
        cell = _section(src,'cell',name)
        pin_a = _section(cell,'pin','A')
        pin_z = _section(cell,'pin','Z')
        axes = set()
        tables = {}
        for edge in ('rise','fall'):
            data = []
            for key in ('cell_'+edge,edge+'_transition',edge+'_power'):
                group = _section(pin_z,key,'(?:Timing|Power)_7_7')
                axes.add((_numbers(group,'index_1'), _numbers(group,'index_2')))
                data.append(_numbers(group,'values'))
            tables[edge] = tuple(data)
        (slew,cap), = axes
        maximum = _value(pin_z,'max_capacitance')
        if (len(slew)!=7 or len(cap)!=7 or maximum!=cap[-1] or
                any(len(t)!=49 for edge in tables.values() for t in edge) or
                any(b<=a for x in (slew,cap) for a,b in zip(x,x[1:]))):
            raise ValueError('unexpected buffer table shape or load ceiling')
        out[name] = Buffer(_value(pin_a,'capacitance'),maximum,_value(cell,'area'),
                           _value(cell,'cell_leakage_power'),slew,cap,tables)
    return out


def load_leaf(lib=LIB, slew_ns=0.05):
    """Stable D=Q with equal zero/one weight. CK totals exclude captures and output events."""
    src = _checked(lib,LIB_SHA)
    dff = _section(src,'cell','DFF_X1')
    mux = _section(src,'cell','MUX2_X1')
    ck = _section(dff,'pin','CK')
    states = {}
    for power in re.split(r'internal_power\s*\(\s*\)\s*{', ck)[1:]:
        condition = re.search(r'when\s*:\s*"([^"]+)"', power)[1]
        if condition not in ('!D & !Q & QN','D & Q & !QN'):
            continue
        total = 0
        for edge in ('fall','rise'):
            group = _section(power,edge+'_power','Hidden_power_7')
            i, fraction = _coord(_numbers(group,'index_1'),slew_ns)
            t = _numbers(group,'values')
            total += (1-fraction)*t[i]+fraction*t[i+1]
        states[condition] = total
    if len(states)!=2:
        raise ValueError('missing DFF idle state')
    def pin_cap(cell,name):
        return _value(_section(cell,'pin',name),'capacitance')
    return dict(mux_A_fF=pin_cap(mux,'A'),mux_B_fF=pin_cap(mux,'B'),mux_S_fF=pin_cap(mux,'S'),
                dff_D_fF=pin_cap(dff,'D'),dff_CK_fF=pin_cap(dff,'CK'),
                dff_area_um2=_value(dff,'area'),mux_area_um2=_value(mux,'area'),
                dff_leak_nW=_value(dff,'cell_leakage_power'),mux_leak_nW=_value(mux,'cell_leakage_power'),
                slew_ns=slew_ns,ck_internal_fJ=sum(states.values())/2,
                ck_net_fJ=pin_cap(dff,'CK')*VOLTAGE**2,ck_internal_by_state_fJ=states)


def sram_output(load_fF,kind='code'):
    """FakeRAM clock-to-Q and linear 20–80% to 30–70% slew conversion in ns."""
    if kind not in NAMES:
        raise ValueError('expected code or scale')
    _, f = _coord((5.0,500.0),load_fF)
    return (0.309 if kind=='code' else 0.302), (0.009+f*(0.227-0.009))*2/3


def _edge_vectors(records):
    # Same adjacency when the output is held for inactive cycles.
    bits = np.unpackbits(records,axis=1,bitorder='little')
    up = ((bits[1:]>bits[:-1]).sum(axis=0)).tolist()
    down = ((bits[1:]<bits[:-1]).sum(axis=0)).tolist()
    return dict(rise=up,fall=down)


def activity(a,t):
    """All 32 tokens of one Qwen3-8B window, excluding unknown-to-known first edges."""
    if (a.shape!=(32,32,128) or a.dtype!='i1' or t.shape!=(32,32) or t.dtype!='<f4'
            or not np.all(np.isfinite(t) & (t>0))):
        raise ValueError('expected int8 activations and positive little-endian FP32 scales')
    # 8 (tokens) x 16 (channels) per beat, then 32 groups of 8 beats.
    code = a.reshape(4,8,32,8,16).transpose(0,2,3,1,4).reshape(1024,128).view('u1')
    scale = t.reshape(4,8,32).transpose(0,2,1).copy().view('u1').reshape(128,32)
    writes = {'code':code,'scale':scale}
    # wave -> row -> address within one wave, replay each 256-beat wave 16 times.
    reads = {k:np.repeat(v.reshape(4,1,-1,v.shape[1]),16,axis=1).reshape(-1,v.shape[1])
             for k,v in writes.items()}
    bits = {k:_edge_vectors(v) for k,v in reads.items()}
    def summarize(vectors):
        return {k:{e:sum(x[e]) for e in ('rise','fall')} for k,x in vectors.items()}
    return dict(bits=bits,read_edges=summarize(bits),
                write_edges=summarize({k:_edge_vectors(v) for k,v in writes.items()}),
                read_words={k:len(v) for k,v in reads.items()},
                write_words={k:len(v) for k,v in writes.items()})


TB = ROOT/'tests/shared_power_tb.sv'
RTL = (ROOT/'rtl/array_sram.sv',ROOT/'rtl/ick_activation_store.sv')
FIXTURE_REPORT = ROOT/'results/array_fixtures.json'
WIDTH = {'code':32, 'scale':256}
COUNT = {'code':32, 'scale':1}


def _macro(path, kind):
    name = NAMES[kind]
    src = _checked(path/(name+'.lib'), MACROS[name][1])
    cell = _section(src,'cell',name)
    internal = {}
    caps = {}
    for pin in ('clk','we_in','ce_in','addr_in','wd_in','w_mask_in'):
        block = _section(cell, 'pin' if pin in ('clk','we_in','ce_in') else 'bus',pin)
        caps[pin] = _value(block,'capacitance')
        powers = re.split(r'internal_power\s*\(\s*\)\s*{',block)[1:]
        if len(powers)!=(2 if pin in ('wd_in','w_mask_in') else 1):
            raise ValueError('unexpected SRAM internal energy tables')
        # Two complementary WE conditions in the locked WD and mask groups
        # carry exactly the same scalar. Charge one once per pin transition.
        numbers = {x for table in powers for edge in ('rise','fall')
                   for x in _numbers(_section(table,edge+'_power','scalar'),'values')}
        internal[pin], = numbers
    out = _section(cell,'bus','rd_out')
    if 'internal_power' in out or _value(out,'max_capacitance')!=500:
        raise ValueError('unexpected output energy model')
    for edge in ('rise','fall'):
        delay, = _numbers(_section(out,'cell_'+edge,'scalar'),'values')
        trans = _section(out,edge+'_transition',name+'_mem_out_slew_template')
        for cap,raw in zip(_numbers(trans,'index_1'),_numbers(trans,'values'),strict=True):
            if sram_output(cap,kind)!=(delay,raw*2/3):
                raise ValueError('SRAM transition lookup changed')
    return dict(name=name,count=COUNT[kind],leak_nW=_value(cell,'cell_leakage_power'),
                input_fF=caps,internal_fJ_per_edge=internal,sha256=MACROS[name][1])


def _pack(a,t):
    # Scalar Python packet order, independent of the NumPy vector calculation.
    for wave in range(4):
        lanes = slice(8*wave,8*wave+8)
        for group in range(32):
            scale = int.from_bytes(t[lanes,group].tobytes(),'little')
            for beat in range(8):
                codes = a[lanes,group,beat*16:beat*16+16]
                yield int.from_bytes(codes.tobytes(),'little'),scale


def _trace(path,payload,ref):
    pins = {k:dict.fromkeys(('addr_in','we_in','ce_in','wd_in','clk','w_mask_in'),0) for k in COUNT}
    previous = [0,0,0,0]
    writes = dict.fromkeys(COUNT,0)
    reads = dict.fromkeys(COUNT,0)
    data = {key:[None,None] for key in ('W','R')}
    counts = {key:{k:dict(rise=0,fall=0) for k in COUNT} for key in ('W','R')}
    last = None
    cycles = 0
    with path.open() as stream:
        for i,line in enumerate(stream):
            cycles += 1
            parts = line.split()
            addr,we,ce,se = (int(v,16) for v in parts[:4])
            action = parts[4]
            if i<1024:
                op,address = 'W',i
            elif i==1024:
                op,address = 'I',0
            else:
                wave,k = divmod(i-1025,4122)
                op,address = ('R' if k<4096 else 'H'),(256*wave+(k%256 if k<4096 else 0))
            if ((op,address)!=(action,addr) or we!=(op=='W') or ce!=(op in ('W','R')) or
                    se!=(ce and addr%8==0)):
                raise ValueError(f'wrong macro event at cycle {i}')
            for kind,enable,prev,shift in (('code',ce,previous[2],0),('scale',se,previous[3],3)):
                pins[kind]['addr_in'] += ((addr^previous[0])>>shift).bit_count()
                pins[kind]['we_in'] += we^previous[1]
                pins[kind]['ce_in'] += enable^prev
                if enable:
                    (writes if we else reads)[kind]+=1
            previous = [addr,we,ce,se]
            if op=='I':
                continue
            word = tuple(int(v,16) for v in parts[5:])
            if op=='H':
                if word!=last:
                    raise ValueError('not held across disabled cycles')
                continue
            if word!=payload[addr]:
                raise ValueError(f'macro data mismatch at cycle {i}')
            for idx,kind in enumerate(('code','scale')):
                old = data[op][idx]
                if old is not None:
                    counts[op][kind]['rise']+=(word[idx]&~old).bit_count()
                    counts[op][kind]['fall']+=(old&~word[idx]).bit_count()
                data[op][idx]=word[idx]
            last = word
    if (cycles!=17513 or counts['R']!=ref['read_edges'] or counts['W']!=ref['write_edges']
            or writes!=ref['write_words'] or reads!=ref['read_words']):
        raise ValueError('reference differs from sampled macro activity')
    for k,p in pins.items():
        p['clk']=2*cycles
        for pin in ('clk','addr_in','we_in','ce_in'):
            p[pin]*=COUNT[k]
        p['wd_in']=sum(counts['W'][k].values())
    return pins


def energy(pins,macros,cycles=17513):
    """Internal edge model and input-capacitor switching, for one A store only."""
    terms = dict(clock_internal=0.,other_internal=0.,clock_pin=0.,other_pin=0.,leakage=0.)
    for k,p in pins.items():
        m = macros[k]
        for pin,count in p.items():
            if type(count) is not int or count<0:
                raise ValueError('invalid transition count')
            part = 'clock' if pin=='clk' else 'other'
            terms[part+'_internal'] += count*m['internal_fJ_per_edge'][pin]*1e-6
            terms[part+'_pin'] += 0.5*count*m['input_fF'][pin]*VOLTAGE**2*1e-6
        terms['leakage'] += cycles*PERIOD_NS*m['leak_nW']*m['count']*1e-9
    terms['dynamic'] = sum(v for k,v in terms.items() if k!='leakage')
    terms['total'] = terms['dynamic']+terms['leakage']
    return terms



def _sta_probes(folder,lib,probes):
    """Cross-check the LUT parser and units with a separate OpenSTA reader."""
    from .array_rtl import run
    widths = ('1','2','4','8','16','32')
    ports = ','.join('a'+x for x in widths)+', output '+','.join('z'+x for x in widths)
    net = [f'module buffers(input clk,{ports});']
    net.extend(f'BUF_X{x} u{x}(.A(a{x}),.Z(z{x}));' for x in widths)
    (folder/'buffers.v').write_text('\n'.join(net+['endmodule','']))
    tcl = ['set_delay_calculator lumped_cap',f'read_liberty "{lib.resolve()}"',
           'read_verilog buffers.v','link_design buffers',
           'create_clock -name core -period 4 [get_ports clk]',
           'set_load 30 [get_ports z*]','set_input_transition 0.05 [get_ports a*]',
           'set_input_delay -clock core 0 [get_ports a*]',
           'set_output_delay -clock core 0 [get_ports z*]',
           'set_power_activity -input -activity 1 -duty 0.5',
           'report_power -instances [get_cells u*] -digits 8']
    for x in widths:
        for edge in ('rise','fall'):
            tcl.append(f'report_checks -from [get_ports a{x}] -{edge}_to [get_ports z{x}] '
                       '-fields {slew capacitance} -digits 8')
    (folder/'buffers.tcl').write_text('\n'.join(tcl)+'\n')
    log = run(['sta','-no_init','-no_splash','-exit','buffers.tcl'],folder)
    observed = {}
    for row in log.splitlines():
        cols = row.split()
        if len(cols)==5 and cols[-1].startswith('u') and cols[-1][1:] in widths:
            x = cols[-1][1:]
            internal,switching,leakage,_total = map(float,cols[:4])
            # Normalize to the capacitive reference; raw report_power density
            # semantics differ between releases. Check leakage independently.
            nominal = 0.5*30*VOLTAGE**2
            observed['BUF_X'+x] = dict(internal_pair_fJ=internal/switching*nominal,
                                          leak_nW=leakage*1e9)
        if len(cols)==7 and cols[4] in ('^','v') and cols[5].endswith('/Z'):
            cap,slew,delay,_time = map(float,cols[:4])
            if abs(cap-30)>1e-4:
                raise ValueError('unexpected OpenSTA load')
            edge = 'rise' if cols[4]=='^' else 'fall'
            observed[cols[6].strip('()')][edge] = [delay,slew]
    _check_probes(probes,observed)
    return dict(sta=run(['sta','-version'],folder).strip(), cells=observed,
                mode='lumped_cap, 50 ps input, 30 fF output; pair energy normalized to 0.5CV^2')


def _check_probes(probes,observed):
    if len(probes)!=6 or set(probes)!=set(observed):
        raise ValueError('incomplete OpenSTA probes')
    for name,lut in probes.items():
        sample = observed[name]
        for edge in ('rise','fall'):
            if not np.allclose(sample[edge],lut[edge][:2],rtol=2e-6,atol=1e-7):
                raise ValueError(f'OpenSTA {name} {edge} timing mismatch')
        if (not np.isclose(sample['leak_nW'],lut['leak_nW'],rtol=2e-6) or
                not np.isclose(sample['internal_pair_fJ'],lut['rise'][2]+lut['fall'][2],rtol=2e-6)):
            raise ValueError(f'OpenSTA {name} switching, internal or leakage mismatch')


def _stages(pins,macros):
    """Assign the falling edge of WE and the address restart to the command phase."""
    fill,execute = {},{}
    for k in COUNT:
        words = 1024 if k=='code' else 128
        addr = sum((i^(i-1)).bit_count() for i in range(1,words))
        n = COUNT[k]
        fill[k] = dict(addr_in=addr*n,we_in=n,ce_in=n if k=='code' else 2*words,
                       wd_in=pins[k]['wd_in'],clk=2*1024*n,w_mask_in=0)
        execute[k] = {pin:count-fill[k][pin] for pin,count in pins[k].items()}
    return dict(load_nJ=energy(fill,macros,1024),command_nJ=energy(execute,macros,16489))


def _budget(pins,macros,edges):
    e = energy(pins,macros)
    pin_counter = 0
    for k in COUNT:
        pin_counter += sum(edges[k].values())
    # Equal distributed load on each line. This scalar is a normalized
    # sensitivity, never an assertion about a real foundry macro.
    added_nJ_per_fF = 0.5*pin_counter*VOLTAGE**2*1e-6
    extra_cycle_nJ = sum(m['count']*(
        (2*m['internal_fJ_per_edge']['clk']+m['input_fF']['clk']*VOLTAGE**2)*1e-6
        +PERIOD_NS*m['leak_nW']*1e-9) for m in macros.values())
    return dict(single_nJ=e,single_by_stage=_stages(pins,macros),private_eight_nJ={k:8*v for k,v in e.items()},
                avoided_seven_nJ={k:7*v for k,v in e.items()},
                extra_ungated_hold_cycle_nJ=extra_cycle_nJ,
                output_sensitivity_nJ_per_added_fF_on_each_bit=added_nJ_per_fF,
                proxy_extra_fF_per_bit_break_even=7*e['total']/added_nJ_per_fF if added_nJ_per_fF else None)


def _sources():
    files = (Path(__file__).resolve(),TB,*RTL,ROOT/'rtl/ick_array.sv',FIXTURE_REPORT)
    return {str(p.relative_to(ROOT)):sha256(p.read_bytes()).hexdigest() for p in files}


def verify_power(report):
    """Recompute unit and arithmetic checks from saved evidence without EDA or private data."""
    base = json.loads(FIXTURE_REPORT.read_text())
    if (report['source_sha256']!=_sources() or report['liberty_sha256']!=LIB_SHA or
            report['fixture_sha256']!=base['npz_sha256'] or
            report['cycles']!=17513 or report['period_ns']!=PERIOD_NS or
            report['voltage_V']!=VOLTAGE or report['production_sram_qualified'] or
            report['silicon_measurement'] or len(report['traces'])!=2):
        raise ValueError('stale or mislabelled power report')
    _check_probes(report['buffer_probes_50ps_30fF'],report['opensta']['cells'])
    macros = report['macros']
    for k,name in NAMES.items():
        if macros[k]['sha256']!=MACROS[name][1] or macros[k]['count']!=COUNT[k]:
            raise ValueError('incorrect SRAM model')
    for r,g in zip(report['traces'],base['activation_groups'],strict=True):
        if (r['activation_sha256']!=g['activation_sha256'] or
                r['scale_fp32_sha256']!=g['scale_fp32_sha256'] or r['layer']!=g['layer'] or
                r['read_words']!={'code':16384,'scale':2048} or
                r['write_words']!={'code':1024,'scale':128}):
            raise ValueError('incorrect window or access count')
        for k in COUNT:
            per_bit = r['bits'][k]
            for edge in ('rise','fall'):
                if (len(per_bit[edge])!=COUNT[k]*WIDTH[k] or
                        sum(per_bit[edge])!=r['read_edges'][k][edge]):
                    raise ValueError('wrong output activity')
            if any(abs(a-b)>1 or min(a,b)<0 or a+b>=r['read_words'][k]
                   for a,b in zip(per_bit['rise'],per_bit['fall'],strict=True)):
                raise ValueError('inconsistent transitions')
            p = r['input_pin_edges'][k]
            if (p['clk']!=2*17513*COUNT[k] or p['we_in']!=2*COUNT[k] or p['w_mask_in'] or
                    p['wd_in']!=sum(r['write_edges'][k].values()) or
                    p['ce_in']!=(32*10 if k=='code' else (2048+128)*2)):
                raise ValueError('wrong macro control activity')
        if r['proxy']!=_budget(r['input_pin_edges'],macros,r['read_edges']):
            raise ValueError('energy accounting mismatch')
    return True


def report(lib,memdir,real):
    import os
    import tempfile
    from .array_rtl import run
    src = _sources()
    base = json.loads(FIXTURE_REPORT.read_text())
    if sha256(real.read_bytes()).hexdigest()!=base['npz_sha256']:
        raise ValueError('unexpected 32-token activation fixture')
    buffers = load_buffers(lib)
    probes = {name:dict(cin_fF=b.cin_fF,max_load_fF=b.max_load_fF,area_um2=b.area_um2,
                        leak_nW=b.leak_nW,rise=list(b.lookup(0.05,30,'rise')),
                        fall=list(b.lookup(0.05,30,'fall'))) for name,b in buffers.items()}
    macros = {k:_macro(memdir,k) for k in COUNT}
    traces = []
    ivl = os.environ.get('IVL_DIR')
    with tempfile.TemporaryDirectory() as tmp, np.load(real,allow_pickle=False) as data:
        tmp=Path(tmp)
        sta = _sta_probes(tmp,lib,probes)
        run(['iverilog',*(['-B',ivl] if ivl else []),'-g2012','-DICK_ARRAY_MACROS',
             '-s','shared_power_tb','-o','sim',*RTL,TB],tmp)
        for g in base['activation_groups']:
            i = g['blocks'][0]
            a,t = data['a'][i],data['t'][i]
            record = activity(a,t)
            payload = list(_pack(a,t))
            (tmp/'payload.hex').write_text(''.join(f'{y:064x}{x:0256x}\n' for x,y in payload))
            run(['vvp',*(['-M',ivl] if ivl else []),'sim'],tmp)
            pins = _trace(tmp/'pins.txt',payload,record)
            record.update(layer=g['layer'],activation_sha256=sha256(a.tobytes()).hexdigest(),
                          scale_fp32_sha256=sha256(t.tobytes()).hexdigest(),input_pin_edges=pins,
                          simulation_trace_sha256=sha256((tmp/'pins.txt').read_bytes()).hexdigest(),
                          proxy=_budget(pins,macros,record['read_edges']))
            traces.append(record)
    result = dict(model='Qwen3-8B',fixture_sha256=base['npz_sha256'],source_sha256=src,
                  liberty_sha256=LIB_SHA,macros=macros,opensta=sta,buffer_probes_50ps_30fF=probes,
                  leaf=load_leaf(lib),cycles=17513,period_ns=PERIOD_NS,voltage_V=VOLTAGE,traces=traces,
                  activation_load_cycles=1024,command_cycles=16489,clock_gated=False,
                  scope='A macro internal, input pin switching, leakage; no output load or wiring',
                  access_energy_characterized=False,production_sram_qualified=False,
                  silicon_measurement=False)
    verify_power(result)
    return result


if __name__=='__main__':
    ap=ArgumentParser(description=__doc__)
    ap.add_argument('--lib',type=Path,default=LIB)
    ap.add_argument('--memdir',type=Path,default=MEMDIR)
    ap.add_argument('--real',type=Path,default=FIXTURE)
    args=ap.parse_args()
    result=report(args.lib,args.memdir,args.real)
    (ROOT/'results/shared_power.json').write_text(json.dumps(result,indent=2,allow_nan=False)+'\n')
    for r in result['traces']:
        print('Layer',r['layer'],r['read_edges'],r['proxy']['single_nJ'])
