"""Route and audit a registered 256x64 SG13G2 SRAM. Default checks committed evidence."""
import argparse
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import re
import resource
import shutil
import subprocess

from .silicon_bank_power import (NS, PROFILES, prepare_loads, required, summarize_power)

ROOT = Path(__file__).resolve().parents[1]
BUILD = ROOT / "build/silicon/bank"
PDK = ROOT / "build/silicon/pdk"
LOCK = ROOT / "configs/sg13g2.json"
CAT = PDK / "catalog/ihp-sg13g2"
LOGIC = CAT / "libs.ref/sg13g2_stdcell"
MEM = CAT / "libs.ref/sg13g2_sram"
TECH = CAT / "libs.tech/librelane"
MACRO = "RM_IHPSG13_1P_256x64_c2_bm_bist"
RTL = ROOT / "rtl/ick_silicon_bank.sv"
TB = ROOT / "tests/silicon_bank_tb.sv"
TCL = ROOT / "constraints/silicon_bank.tcl"
OUT = ROOT / "results/silicon_bank.json"
FILES = (LOCK, RTL, TB, TCL, Path(__file__).resolve(), ROOT/"tools/silicon_bank_power.py")
ROWS = (10, 15)
PVT = {"typ": [1.20, 25, 25], "slow": [1.08, 125, 125], "fast": [1.32, -40, -55]}
IVL = ROOT / "build/eda/usr/lib/x86_64-linux-gnu/ivl"
OR = ROOT / "build/physical07/local"
CORNER = "typ_1p20V_25C"
LOGIC_LIB = LOGIC/f"lib/sg13g2_stdcell_{CORNER}.lib"
MEM_LIB = MEM/f"lib/{MACRO}_{CORNER}.lib"
SIM_OK = "BANK_OK cycles=2953 writes=1025 reads=1389"


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def sources():
    return {str(f.relative_to(ROOT)): digest(f) for f in FILES}


def limit():
    resource.setrlimit(resource.RLIMIT_AS, (1900*1024**2,1900*1024**2))


def run(d, log, cmd, **flags):
    env = dict(os.environ, L=str(LOGIC), M=str(MEM), T=str(TECH), BANK=MACRO, OMP_NUM_THREADS="2",
               OPENBLAS_NUM_THREADS="1", PATH=str(ROOT/"build/eda/usr/bin")+":"+os.environ["PATH"])
    for key in ("BANK_CORNER","BANK_PROFILE","BANK_ROWS"):
        env.pop(key, None)
    env.update(flags)
    env["LD_LIBRARY_PATH"] = ":".join(filter(None, [str(OR/"opt/or-tools/lib"),
                               str(OR/"usr/lib/x86_64-linux-gnu"),env.get("LD_LIBRARY_PATH")]))
    with (d/log).open("w") as f:
        res = subprocess.run(cmd, cwd=d, env=env, preexec_fn=limit, stdout=f,
                             stderr=subprocess.STDOUT, timeout=480)
    if res.returncode:
        raise RuntimeError(f"{cmd[0]} failed, see {d/log}\n"+(d/log).read_text()[-720:])
    return (d/log).read_text()


def synthesize():
    (BUILD/"bank.ys").write_text(f"""read_liberty -lib "{MEM_LIB}"
read_verilog -sv "{RTL}"
hierarchy -check -top ick_silicon_bank
synth -top ick_silicon_bank -noabc
dfflibmap -liberty "{LOGIC_LIB}"
abc -liberty "{LOGIC_LIB}"
hilomap -hicell sg13g2_tiehi L_HI -locell sg13g2_tielo L_LO
stat
write_verilog -noattr -noexpr -nodec -nohex mapped.v
""")
    run(BUILD, "synth.log", ["yosys","-s","bank.ys"])


def adapt_functional_model():
    # Icarus leaves $setuphold delayed nets undriven. Keep the UDP and function logic
    # but explicitly tie the delayed copies to the corresponding zero-delay inputs.
    s = (LOGIC/"verilog/sg13g2_stdcell.v").read_text()
    s = re.sub(r"\bspecify\b.*?\bendspecify\b", "", s, flags=re.S)
    def direct(match):
        return match[0] + "\n" + "\n".join(f"assign delayed_{q} = {q};"
            for q in re.findall(r"delayed_(\w+)", match[0]))
    s = re.sub(r"wire delayed_[^;]*;", direct, s)
    (BUILD/"functional.v").write_text(s)


def simulate(d, source, kind):
    exe = kind+".vvp"
    run(d, kind+".compile", ["iverilog", *(["-B"+str(IVL)] if IVL.exists() else []),
        "-g2012","-DFUNCTIONAL","-s","silicon_bank_tb","-o",exe,
        MEM/"verilog/RM_IHPSG13_1P_core_behavioral_bm_bist.v", MEM/f"verilog/{MACRO}.v",
        LOGIC/"verilog/sg13g2_udp.v",BUILD/"functional.v",source,TB])
    runner = ["vvp","-N",*(["-M"+str(IVL)] if IVL.exists() else []),exe]
    required(SIM_OK in run(d,kind+".sim",runner), f"{kind} simulation failed")
    return runner


def spef_caps(text):
    required("*C_UNIT 1 PF" in text and "*R_UNIT 1 OHM" in text, "SPEF units")
    names = dict(re.findall(r"^\*(\d+) (\S+)$", text, re.M))
    nets = re.findall(r"^\*D_NET \*(\d+) (\S+)",text,re.M)
    caps = {names[i]:float(v) for i,v in nets}
    required(len(caps) == len(nets) and min(caps.values()) >= 0, "duplicate/negative SPEF")
    required(text.count("\n*RES\n") == len(nets) == text.count("\n*CAP\n"), "SPEF sections")
    return caps


def audit_def(text, lef, caps):
    required("UNITS DISTANCE MICRONS 1000 ;" in text, "DEF units")
    x,y = map(int,re.search(r"u_ram "+MACRO+r" \+ FIXED \( (\d+) (\d+) \) N", text).groups())
    components = text.split("\nCOMPONENTS ")[1].split("END COMPONENTS")[0]
    types = dict(re.findall(r"^    - (\S+) (\S+)",components,re.M))
    required(len(types)==int(components.split()[0]) and Counter(types.values())[MACRO]==1, "components")
    nets = text.split("\nNETS ")[1].split("END NETS")[0]
    routed = dict(re.findall(r"^    - (\S+) (.*?) \+ USE (?:CLOCK|SIGNAL)",nets,re.M|re.S))
    required(set(routed)==caps.keys() and len(caps)==int(nets.split()[0]), "SPEF / DEF signal net mismatch")
    macro_pins = []
    for pins in routed.values():
        for pin in re.findall(r"\( u_ram (\S+) \)", pins):
            macro_pins.append(pin)
            if pin.startswith("A_BIST") or pin == "A_DLY":
                high = pin == "A_DLY"
                driver = re.search(r"\( (\S+) L_"+("HI" if high else "LO")+r" \)",pins)
                required(driver and types[driver[1]]==("sg13g2_tiehi" if high else "sg13g2_tielo"),
                         f"invalid tie {pin}")
    required(len(set(macro_pins))==len(macro_pins)==346, "missing SRAM signal pins")
    special = text.split("SPECIALNETS 2 ;")[1].split("END SPECIALNETS")[0]
    pg = {}
    for pin,rail in (("VDD!","VDD"),("VDDARRAY!","VDD"),("VSS!","VSS")):
        net = special.split(f"    - {rail} ")[1].split(" ;",1)[0]
        required(f"( * {pin} )" in net, "power global tie")
        vias = [(int(a),int(b)) for a,b in re.findall(
            r"Metal4 0 \+ SHAPE STRIPE \( (\d+) (\d+) \) via4_5_",net)]
        rects = re.findall(r"RECT (\S+) (\S+) (\S+) (\S+) ;",
                          lef.split("  PIN "+pin+"\n")[1].split("  END "+pin)[0])
        counts = []
        for rect in rects:
            a,b,c,e = [round(float(n)*1000) for n in rect]
            counts.append(sum(a+x<u<c+x and b+y<v<e+y for u,v in vias))
        required(counts and min(counts)>0, f"uncontacted {pin} M4 port")
        pg[pin] = dict(ports=len(rects),min_via_arrays=min(counts),via_arrays=sum(counts))
    return dict(cell_counts=dict(Counter(types.values())), macro_origin_um=[x/1000,y/1000], macro_pg=pg,
                clock_loads=sum(k.startswith("clkload") for k in types))


def timing(d,c):
    log = (d/f"{c}.log").read_text()
    expected = {"u_ram/A_BIST_"+k for k in ("WEN","MEN","REN")}
    for key,n in (("BM",64),("DIN",64),("ADDR",8)):
        expected.update(f"u_ram/A_BIST_{key}[{i}]" for i in range(n))
    required("139 unconstrained endpoints" in log and set(re.findall(r"^  (u_ram/\S+)$",log,re.M))==expected,
             "unexpected unconstrained endpoint")
    missing = re.search(r"Found (\d+) unannotated drivers\.\n(.*?)Found 0 partially",log,re.S)
    required(missing and int(missing[1])==3 and set(missing[2].split()) ==
             {"clkload0/X","clkload1/X","clkload2/Y"}, "unannotated nets")
    required(not (d/f"{c}.violators").read_text().strip(), "slew/capacitance/pulse")
    margins = [float(x) for x in re.findall(r"([.\d-]+) \(MET\)",log)]
    required(len(margins)==3,"missing electrical or pulse-width check")
    result = dict(voltage_logicC_sramC=PVT[c], unannotated_dummy_outputs=3, unconstrained_tied_bist=139,
                  slew_slack_ns=margins[0], cap_slack_fF=round(margins[1]*1000,4),
                  pulse_slack_ns=margins[2],setup_skew_including_uncertainty_ns=float(
                      re.search(r"([.\d-]+) setup skew",log)[1]))
    for mode,kind,slack in zip(("min","max"),("hold","setup"),re.findall(r"worst slack ([.\d-]+)",log),strict=True):
        checks = json.loads((d/f"{c}.{mode}.json").read_text())["checks"]
        groups = {}
        for path in checks:
            start,end = path["startpoint"],path["endpoint"]
            group = ("sram_read" if start.startswith("u_ram/A_DOUT") else
                     "sram_inputs" if end.startswith("u_ram/") else "outputs" if "/" not in end else
                     "input_ff" if "/" not in start else "internal_ff")
            groups.setdefault(group,[]).append(path)
        required(len({path["endpoint"] for path in checks})==len(checks)==409 and
                 len(groups["sram_inputs"])==139 and len(groups["sram_read"])==64 and len(groups["outputs"])==65,
                 f"lost {mode} paths")
        worst = min(checks,key=lambda x:x["slack"])
        required(abs(worst["slack"]*1e9-float(slack))<0.001,"STA worst path mismatch")
        result[kind]=dict(slack_ns=float(slack), start=worst["startpoint"], end=worst["endpoint"],
            groups={k:dict(endpoints=len(paths),worst_ns=round(min(p["slack"] for p in paths)*1e9,6))
                    for k,paths in groups.items()})
    result["zero_setup_slack_period_ns"]=round(NS-result["setup"]["slack_ns"],5)
    return result


def harvest(d, rows):
    log = (d/"road.log").read_text()
    sta = (d/"typ.log").read_text()
    def last(pattern):
        return int(re.findall(pattern,log)[-1])
    drc = last(r"Number of violations = (\d+)")
    required(not drc and not (d/"bank.drc").read_text().strip(), "router violations")
    required(all(f"All shapes on net {k} are connected" in sta for k in ("VDD","VSS")) and
             "Found 0 net violations" in sta and "Found 0 pin violations" in sta, "PSM or antenna")
    spef = (d/"raw.spef").read_text()
    cap = spef_caps(spef)
    normalized = re.sub(r"^\*DATE .*", '*DATE "unspecified"', spef, flags=re.M)
    (d/"bank.spef").write_text(normalized)
    layout = (d/"routed.def").read_text()
    physical = audit_def(layout, (MEM/f"lef/{MACRO}.lef").read_text(), cap)
    w,h = [int(x)/1000 for x in re.search(r"DIEAREA \( 0 0 \) \( (\d+) (\d+) \)", layout).groups()]
    route = dict(rows=rows, die_um=[w,h], area_mm2=round(w*h/1e6,10),
        openroad_version=re.search(r'\*VERSION "([^"]+)"',spef)[1],
        cell_area_um2=last(r"Design area (\d+) u"), **physical,
        cts_buffers=last(r"Created (\d+) clock buffers"), hold_buffers=last(r"Inserted (\d+) hold buffers"),
        wire_um=last(r"Total wire length = (\d+) um"), vias=last(r"Total number of vias = (\d+)"),
        drt_violations=drc, antenna_violations=0, psm_connected=["VDD","VSS"],
        warnings=dict(Counter(re.findall(r"\[WARNING (\w+-\d+)\]", log))),
        spef_nets=len(cap), spef_sum_D_NET_pF_including_repeated_coupling=round(sum(cap.values()),7),
        timing={c:timing(d,c) for c in PVT}, sha256={f:digest(d/f) for f in ("routed.v","routed.def","bank.spef")})
    return route, cap


def build(openroad, reuse):
    os.environ.update(OPENBLAS_NUM_THREADS="1", OMP_NUM_THREADS="1", MKL_NUM_THREADS="1")
    from .silicon_pdk import check as check_pdk
    check_pdk()
    BUILD.mkdir(parents=True,exist_ok=True)
    if not reuse:
        synthesize()
    adapt_functional_model()
    simulate(BUILD, RTL,"rtl")
    simulate(BUILD, BUILD/"mapped.v","mapped")
    orcmd = [openroad,"-threads","2","-no_init","-no_splash","-exit",TCL]
    layouts = []
    for rows in ROWS:
        print(f"SG13G2 {rows} rows",flush=True)
        d = BUILD/str(rows)
        d.mkdir(exist_ok=True)
        if not reuse:
            shutil.copyfile(BUILD/"mapped.v",d/"mapped.v")
            run(d,"road.log",orcmd,BANK_ROWS=str(rows))
        required(digest(BUILD/"mapped.v")==digest(d/"mapped.v"), "netlist mismatch")
        sim = simulate(d,d/"routed.v","routed")
        for c in PVT:
            run(d,f"{c}.log",orcmd,BANK_CORNER=c)
        route, cap = harvest(d,rows)
        route["tt_profiles"] = {}
        for profile in PROFILES:
            log = run(d,f"{profile}.sim",sim+["+PROFILE="+profile])
            required(re.search("PROFILE_OK +"+profile,log), "traffic simulation")
            events, outputs = prepare_loads(d,profile,cap,MEM_LIB.read_text(),LOGIC_LIB.read_text(),
                                            (LOGIC/"lef/sg13g2_tech.lef").read_text())
            run(d,profile+".log",orcmd,BANK_CORNER="typ",BANK_PROFILE=profile)
            route["tt_profiles"][profile] = summarize_power(d,profile,events,outputs)
        layouts.append(route)
    return dict(schema=1,macro=MACRO,pdk_commit=json.loads(LOCK.read_text())["commit"],
                sources=sources(),clock_period_ns=NS,rcx="IHP_rcx_patterns.rules / nominal only",
                corner_order=["V","logic_degC","sram_degC"],
                functional_simulation={"rtl":SIM_OK,"mapped":SIM_OK,**{f"routed_{r}":SIM_OK for r in ROWS}},
                limitations=["fast uses different logic and SRAM temperatures",
                             "No independent signoff DRC, LVS, corner RC, OCV or dynamic supply analysis",
                             "OpenSTA misses black-box output switching. Adjusted pin charging and SRAM events only",
                             "PDNSim uses static four-corner taps and equal split across macro supply pins"],
                layouts=layouts)


def verify(data):
    """Dependency-free artifact check. For fresh physical evidence use --run."""
    required(data["schema"]==1 and data["sources"]==sources() and data["macro"]==MACRO and
             data["pdk_commit"]==json.loads(LOCK.read_text())["commit"], "source revision changed")
    required(data["clock_period_ns"]==NS and tuple(x["rows"] for x in data["layouts"])==ROWS, "layout list")
    required(all(data["functional_simulation"][k]==SIM_OK for k in ("rtl","mapped","routed_10","routed_15")),
             "functional simulation missing")
    for route in data["layouts"]:
        w,h = route["die_um"]
        cells=route["cell_counts"]
        required(abs(w*h/1e6-route["area_mm2"])<1e-9 and cells[MACRO]==1 and
                 sum(v for k,v in cells.items() if k.startswith("sg13g2_dfrbpq_"))==205, "geometry or cells")
        required(route["drt_violations"]==route["antenna_violations"]==0 and route["psm_connected"]==["VDD","VSS"]
                 and route["spef_nets"]>1000 and route["wire_um"]>0 and route["vias"]>0 and
                 route["warnings"].get("DRT-0349")==10, "physical checks")
        for pin,n in (("VDD!",68),("VSS!",68),("VDDARRAY!",64)):
            pg=route["macro_pg"][pin]
            required(pg["ports"]==n and pg["min_via_arrays"]>0, "macro power coverage")
        for corner,values in PVT.items():
            record = route["timing"][corner]
            required(record["voltage_logicC_sramC"]==values and record["unconstrained_tied_bist"]==139 and
                     record["unannotated_dummy_outputs"]==3, "corner or path coverage changed")
            required(min(record[k] for k in ("slew_slack_ns","cap_slack_fF","pulse_slack_ns"))>=0,"electrical")
            for mode in ("setup","hold"):
                m = record[mode]
                g = m["groups"]
                required(sum(v["endpoints"] for v in g.values())==409 and g["sram_inputs"]["endpoints"]==139
                         and g["sram_read"]["endpoints"]==64 and m["slack_ns"]>=0 and
                         abs(m["slack_ns"]-min(v["worst_ns"] for v in g.values()))<0.001,"timing coverage")
            required(abs(record["zero_setup_slack_period_ns"]+record["setup"]["slack_ns"]-NS)<1e-5,
                     "setup budget")
        for mode,clk in zip(PROFILES,(0.,49.634,63.4365)):
            p=route["tt_profiles"][mode]
            required(p["transitions"]["A_CLK"]==512 and p["sram_clk_pJ"]==clk and p["annotated_pins"]>2000,
                     "activity or mode")
            expected = (p["opensta_raw_pJ"]-p["opensta_macro_raw_internal_pJ"]+clk+p["sram_inputs_pJ"]+
                        p["sram_output_wire_and_d_pJ"]+p["ff_output_wire_and_port_pJ"])
            required(abs(expected-p["adjusted_estimate_pJ"])<1e-5 and abs(expected/NS-p["adjusted_mW"])<1e-5,
                     "energy balance")
            for rail in ("VDD","VSS"):
                r = p["dc"][rail]
                required(len(r["source_xy_um"])==4 and r["worst_grid_mV"]>0 and
                         abs(r["current_mA"]*1.2/p["adjusted_mW"]-1)<0.001, "IR current")
                solver=r["solver"]
                sweeps=solver["separated_stripes"]
                required(len(solver["extra_taps_xy_um"])==len(solver["extra_ring_taps_xy_um"])==4 and solver["max_kcl_error_A"]<1e-9 and
                         solver["terminal_max_error_uV"]<5 and
                         abs(sum(solver["source_mA"])-r["current_mA"])<1e-5 and
                         [x["non_array_share"] for x in sweeps]==([0.2,0.5,0.8] if rail=="VDD" else [None])
                         and all(0<x["eight_taps_worst_mV"]<=x["worst_mV"] and
                                 0<x["eight_ring_taps_worst_mV"]<=x["worst_mV"] and
                                 0<x["eight_taps_loss_uW"]<=x["loss_uW"] for x in sweeps),
                         "DC solver mismatch")
    return True


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    operation=parser.add_mutually_exclusive_group()
    operation.add_argument("--run",action="store_true",help="rebuild from locked PDK and local EDA tools")
    operation.add_argument("--check",action="store_true",help="offline source and results audit (default)")
    operation.add_argument("--reuse-route",action="store_true",help="reuse local ODB, DEF and SPEF for analysis")
    parser.add_argument("--openroad",type=Path,default=OR/"usr/bin/openroad")
    parser.add_argument("--out",type=Path,default=OUT)
    args=parser.parse_args()
    if args.run or args.reuse_route:
        data=build(args.openroad.resolve(),args.reuse_route)
        verify(data)
        args.out.write_text(json.dumps(data,indent=2,allow_nan=False)+"\n")
    else:
        verify(json.loads(args.out.read_text()))
    print("SG13G2 registered SRAM bank checks passed")


if __name__=="__main__":
    main()
