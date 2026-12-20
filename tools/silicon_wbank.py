"""Physical and timing regression for one 16 KiB SG13G2 weight SRAM."""
import argparse
from collections import Counter
import json
import os
from pathlib import Path
import re
import resource
import subprocess

from . import silicon_bank as base
from .silicon_bank import ROOT, MEM, TECH, LOGIC, LOGIC_LIB, PVT, OR, IVL, LOCK, digest, required

NAME="RM_IHPSG13_1P_2048x64_c2_bm_bist"
TOP="ick_silicon_wbank"
TCL=ROOT/"constraints/silicon_wbank.tcl"
RTL=ROOT/f"rtl/{TOP}.sv"
OUT=ROOT/"results/silicon_wbank.json"
BUILD=ROOT/"build/silicon/wbank"
CAP_KIB=978000


def sources():
    files=[TCL,RTL,LOCK,Path(__file__).resolve(),Path(base.__file__),base.TB]
    return {str(f.relative_to(ROOT)):digest(f) for f in files}


def limit():
    resource.setrlimit(resource.RLIMIT_AS,(CAP_KIB*1024,)*2)
    resource.setrlimit(resource.RLIMIT_CORE,(0,0))


def run(directory,log,cmd,**flags):
    env={k:v for k,v in os.environ.items() if not k.startswith(("WBANK_","BANK_"))}
    env.update(L=str(LOGIC),M=str(MEM),T=str(TECH),BANK=NAME,OMP_NUM_THREADS="2",
               OPENBLAS_NUM_THREADS="1",MALLOC_ARENA_MAX="1",**flags)
    env["PATH"]=str(ROOT/"build/eda/usr/bin")+":"+env["PATH"]
    env["LD_LIBRARY_PATH"]=":".join(filter(None,[str(OR/"opt/or-tools/lib"),
        str(OR/"usr/lib/x86_64-linux-gnu"),env.get("LD_LIBRARY_PATH")]))
    with (directory/log).open("w") as f:
        proc=subprocess.run(cmd,env=env,cwd=directory,stdout=f,stderr=subprocess.STDOUT,
                            preexec_fn=limit,timeout=300)
    if proc.returncode:
        raise RuntimeError(f"{directory/log} failed\n"+(directory/log).read_text()[-500:])


def layout(d,openroad,fix):
    d.mkdir(parents=True,exist_ok=True)
    (d/"bank.ys").write_text(f"""read_liberty -lib "{MEM}/lib/{NAME}_{base.CORNER}.lib"
read_verilog -sv "{RTL}"
hierarchy -check -top {TOP}
synth -top {TOP} -noabc
dfflibmap -liberty "{LOGIC_LIB}"
abc -liberty "{LOGIC_LIB}"
hilomap -hicell sg13g2_tiehi L_HI -locell sg13g2_tielo L_LO
stat
write_verilog -noattr -noexpr -nodec -nohex mapped.v
""")
    run(d,"synth.log",["yosys","-s","bank.ys"])
    cmd=[openroad,"-threads","2","-no_init","-no_splash","-exit",TCL]
    run(d,"road.log",cmd,WBANK_FIX=str(int(fix)))
    run(d,"grt.log",cmd,WBANK_GRT="1")
    run(d,"drt.log",cmd,WBANK_DRT="1")
    for c in PVT:
        run(d,c+".log",cmd,BANK_CORNER=c)
    if fix:
        run(d,"six.log",cmd,BANK_CORNER="slow",WBANK_SIX="1")
        # Save the extra failure without replacing the 10 ns path evidence.
        for suffix in ("max.json","min.json","violators"):
            (d/f"slow.{suffix}").replace(d/f"six.{suffix}")
        run(d,"slow.log",cmd,BANK_CORNER="slow")


def simulation(d):
    # Expand both walking sweeps to cover all eleven address bits.
    tb=base.TB.read_text().replace("ick_silicon_bank",TOP).replace("[7:0]","[10:0]")
    tb=tb.replace("[0:255]","[0:2047]").replace("i<256;","i<2048;").replace("i=255;","i=2047;")
    (d/"tb.sv").write_text(tb)
    iv=["iverilog",*(["-B"+str(IVL)] if IVL.exists() else []),"-g2012","-DFUNCTIONAL",
        "-s","silicon_bank_tb","-o","probe.vvp",MEM/f"verilog/{NAME}.v",
        MEM/"verilog/RM_IHPSG13_1P_core_behavioral_bm_bist.v"]
    # The standard-cell UDP is retained. Icarus cannot drive setuphold delayed ports.
    model=(LOGIC/"verilog/sg13g2_stdcell.v").read_text()
    model=re.sub(r"\bspecify\b.*?\bendspecify\b","",model,flags=re.S)
    model=re.sub(r"wire delayed_[^;]*;",lambda m:m[0]+"\n"+"\n".join(
        f"assign delayed_{v} = {v};" for v in re.findall(r"delayed_(\w+)",m[0])),model)
    (d/"functional.v").write_text(model)
    status={}
    for stage,source in [("rtl",RTL),("routed",d/"routed.v")]:
        run(d,stage+".compile",iv+[LOGIC/"verilog/sg13g2_udp.v","functional.v",source,"tb.sv"])
        run(d,stage+".sim",["vvp","-N",*(["-M"+str(IVL)] if IVL.exists() else []),"probe.vvp"])
        line=(d/(stage+".sim")).read_text().splitlines()[0]
        required(line.startswith("BANK_OK cycles=8329 "),"incomplete address sweep")
        status[stage]=line
    required(status["rtl"]==status["routed"],"simulation mismatch")
    return status


def timing(d,c):
    log=(d/f"{c}.log").read_text()
    bist={"u_ram/A_BIST_"+n for n in ("MEN","REN","WEN")}
    for key,n in (("ADDR",11),("DIN",64),("BM",64)):
        bist.update(f"u_ram/A_BIST_{key}[{i}]" for i in range(n))
    required("142 unconstrained endpoints" in log and set(re.findall(r"^  (u_ram/\S+)$",log,re.M))==bist,
             "unexpected unconstrained pins")
    missing=re.search(r"Found (\d+) unannotated drivers\.\n(.*?)Found 0 partially",log,re.S)
    required(missing and int(missing[1])==2 and set(missing[2].split())=={"clkload0/Y","clkload1/X"},
             "missing parasitics")
    margins=[float(s) for s in re.findall(r"([.\d-]+) \(MET\)",log)]
    required(len(margins)==3 and not (d/f"{c}.violators").read_text().strip(),"electrical failure")
    record=dict(period_ns=6 if c=="six" else 10,voltage_logicC_sramC=PVT["slow" if c=="six" else c],
                unconstrained_tied_bist=142,unannotated_dummy_outputs=2,
                slew_slack_ns=margins[0],cap_slack_fF=round(margins[1]*1000,4),pulse_slack_ns=margins[2])
    for suffix,kind,slack in zip(("min","max"),("hold","setup"),re.findall(r"worst slack ([.\d-]+)",log),strict=True):
        paths=json.loads((d/f"{c}.{suffix}.json").read_text())["checks"]
        endpoints={p["endpoint"] for p in paths}
        mac=[p for p in paths if p["endpoint"].startswith("u_ram/")]
        outs=[p for p in paths if p["startpoint"].startswith("u_ram/A_DOUT")]
        required(len(endpoints)==len(paths)==415 and len(mac)==142 and len(outs)==64,"lost active endpoints")
        worst=min(paths,key=lambda p:p["slack"])
        required(abs(worst["slack"]*1e9-float(slack))<0.002,"wrong worst slack")
        men=next(p for p in mac if p["endpoint"]=="u_ram/A_MEN")
        record[kind]=dict(slack_ns=float(slack),violations=sum(p["slack"]<0 for p in paths),
                          endpoint_count=len(paths),start=worst["startpoint"],end=worst["endpoint"],
                          men_slack_ns=round(men["slack"]*1e9,6))
    return record


def collect(d,fix):
    details=(d/"drt.log").read_text()
    log=(d/"road.log").read_text()+details
    typ=(d/"typ.log").read_text()
    layout=(d/"routed.def").read_text()
    spef=(d/"raw.spef").read_text()
    (d/"bank.spef").write_text(re.sub(r"^\*DATE .*", '*DATE "unspecified"',spef,flags=re.M))
    caps=base.spef_caps(spef)
    cells=dict(re.findall(r"^    - (\S+) (\S+)",layout.split("\nCOMPONENTS ")[1].split("END COMPONENTS")[0],re.M))
    required(sum(v.startswith("sg13g2_dfrbpq_") for v in cells.values())==208 and cells["u_ram"]==NAME,
             "unexpected cell count")
    required(("men_delay" in cells)==fix,"missing/double hold repair")
    signals=layout.split("\nNETS ")[1].split("END NETS")[0]
    nets=dict(re.findall(r"^    - (\S+) (.*?) \+ USE (?:CLOCK|SIGNAL)",signals,re.S|re.M))
    required(set(nets)==set(caps) and len(nets)==int(signals.split()[0]),"SPEF coverage")
    pins=re.findall(r"\( u_ram (\S+) \)",signals)
    required(len(set(pins))==len(pins)==352,"lost macro pin")
    for p in nets.values():
        if "( u_ram A_BIST" in p or "( u_ram A_DLY" in p:
            high="( u_ram A_DLY" in p
            driver=re.search(r"\( (\S+) L_"+("HI" if high else "LO")+r" \)",p)
            required(driver and cells[driver[1]]==("sg13g2_tiehi" if high else "sg13g2_tielo"),"constant tie")
    if fix:
        required("( u_ram A_MEN )" in nets["men_after_delay"] and "( men_delay X )" in nets["men_after_delay"]
                 and "( men_delay A )" in signals and cells["men_delay"]=="sg13g2_dlygate4sd3_1","hold repair")
    x,y=map(int,re.search(r"u_ram "+NAME+r" \+ FIXED \( (\d+) (\d+) \) N",layout).groups())
    w,h=[int(a)/1000 for a in re.search(r"DIEAREA \( 0 0 \) \( (\d+) (\d+) \)",layout).groups()]
    lef=(MEM/f"lef/{NAME}.lef").read_text()
    pg={}
    for pin,rail in (("VDD!","VDD"),("VDDARRAY!","VDD"),("VSS!","VSS")):
        part=layout.split("SPECIALNETS 2 ;")[1].split(f"    - {rail} ")[1].split(" ;",1)[0]
        required(f"( * {pin} )" in part and f"All shapes on net {rail} are connected" in typ,"supply open")
        vias=[(int(a),int(b)) for a,b in re.findall(r"Metal4 0 \+ SHAPE STRIPE \( (\d+) (\d+) \) via4_5_",part)]
        bounds=re.findall(r"RECT (\S+) (\S+) (\S+) (\S+) ;",lef.split("  PIN "+pin+"\n")[1].split("  END "+pin)[0])
        hits=[]
        for rect in bounds:
            a,b,c,e=[round(float(v)*1000) for v in rect]
            hits.append(sum(a+x<u<c+x and b+y<v<e+y for u,v in vias))
        required(min(hits)>0,"missing macro power contact")
        pg[pin]=dict(port_count=len(hits),min_via_arrays=min(hits),via_arrays=sum(hits))
    required("Found 0 net violations" in typ and "Found 0 pin violations" in typ,"antenna")
    def last(pat):
        return int(re.findall(pat,log)[-1])
    required(not last(r"Number of violations = (\d+)") and not (d/"bank.drc").read_text().strip(),"DRT")
    result=dict(area_mm2=round(w*h/1e6,10),die_um=[w,h],cell_area_um2=last(r"Design area (\d+) u"),
                openroad_version=re.search(r'\*VERSION "([^"]+)"',spef)[1],
                cts_buffers=last(r"Created (\d+) clock buffers"),hold_buffers=last(r"Inserted (\d+) hold buffers"),
                cell_counts=dict(Counter(cells.values())),wire_um=last(r"Total wire length = (\d+) um"),
                vias=last(r"Total number of vias = (\d+)"),drt_violations=0,antenna_violations=0,
                macro_pg=pg,psm_connected=["VDD","VSS"],spef_nets=len(caps),
                warnings=dict(Counter(re.findall(r"\[WARNING (\w+-\d+)\]",log))),
                timing={c:timing(d,c) for c in PVT},sha256={f:digest(d/f) for f in ("routed.v","routed.def","bank.spef")})
    if fix:
        result["slow_6ns"]=timing(d,"six")
        result["simulation"]=simulation(d)
    return result


def build(openroad,reuse=False):
    from .silicon_pdk import check
    check()
    result=dict(schema=1,sources=sources(),macro=NAME,pdk_commit=json.loads(LOCK.read_text())["commit"],
                macro_size_um=[784.48,626.7],capacity_bytes=2048*8,rcx="nominal IHP_rcx_patterns.rules",
                limitation="fast corner mixes logic -40 C and SRAM -55 C. No corner RC, GDS signoff or IR.",
                address_space_limit_KiB=CAP_KIB)
    for variant in ("base","fixed"):
        directory=BUILD/variant
        fixed=variant=="fixed"
        if not reuse:
            layout(directory,openroad,fixed)
        result[variant]=collect(directory,fixed)
    return result


def verify_wbank(r):
    required(r["schema"]==1 and r["sources"]==sources() and r["macro"]==NAME and
             r["capacity_bytes"]==16384 and r["pdk_commit"]==json.loads(LOCK.read_text())["commit"],
             "weight SRAM identity or source drift")
    for variant in ("base","fixed"):
        x=r[variant]
        w,h=x["die_um"]
        required([w,h]==[810.24,706.86] and abs(w*h/1e6-x["area_mm2"])<1e-10 and
                 x["drt_violations"]==x["antenna_violations"]==0 and x["spef_nets"]>1000 and
                 x["wire_um"]>0 and x["vias"]>0 and x["warnings"].get("DRT-0349")==10,"routing evidence")
        required(x["psm_connected"]==["VDD","VSS"] and x["cell_counts"][NAME]==1 and
                 x["cell_counts"]["sg13g2_dlygate4sd3_1"]==x["hold_buffers"]+int(variant=="fixed"),
                 "incorrect delay fix or supplies")
        for pin,expected in (("VDD!",68),("VDDARRAY!",64),("VSS!",68)):
            p=x["macro_pg"][pin]
            required(p["port_count"]==expected and p["min_via_arrays"]>0,"missing supply port")
        for corner,values in PVT.items():
            c=x["timing"][corner]
            required(c["period_ns"]==10 and c["voltage_logicC_sramC"]==values and
                     c["unannotated_dummy_outputs"]==2 and c["unconstrained_tied_bist"]==142 and
                     min(c[k] for k in ("slew_slack_ns","cap_slack_fF","pulse_slack_ns"))>0,
                     "corner or electrical evidence")
            for kind in ("hold","setup"):
                m=c[kind]
                failed=(variant,corner,kind)==("base","slow","hold")
                required(m["endpoint_count"]==415 and m["violations"]==int(failed)
                         and (m["slack_ns"]<0)==failed and abs(m["slack_ns"])<10,"timing evidence")
                if failed:
                    required(m["start"]=="rst_n" and m["end"]=="u_ram/A_MEN","unexpected hold failure")
    x=r["fixed"]
    six=x["slow_6ns"]
    required(six["period_ns"]==6 and six["voltage_logicC_sramC"]==PVT["slow"] and
             six["setup"]["violations"]==64 and six["setup"]["slack_ns"]<0 and
             six["hold"]["violations"]==0 and six["setup"]["start"].startswith("u_ram/A_DOUT[") and
             abs(six["setup"]["slack_ns"]+4-x["timing"]["slow"]["setup"]["slack_ns"])<1e-4,
             "missing six-nanosecond failure")
    required(x["simulation"]==dict.fromkeys(("rtl","routed"),"BANK_OK cycles=8329 writes=2817 reads=4973"),
             "simulation coverage")
    return True


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    modes=parser.add_mutually_exclusive_group()
    modes.add_argument("--check",action="store_true",help="offline artifact verification (default)")
    modes.add_argument("--run",action="store_true",help="synthesize, route and analyze both variants")
    modes.add_argument("--reuse-route",action="store_true",help="audit existing evidence and rerun simulation")
    parser.add_argument("--openroad",type=Path,default=OR/"usr/bin/openroad")
    parser.add_argument("--out",type=Path,default=OUT)
    args=parser.parse_args()
    if args.run or args.reuse_route:
        result=build(args.openroad.resolve(),args.reuse_route)
        verify_wbank(result)
        args.out.write_text(json.dumps(result,indent=2,allow_nan=False)+"\n")
    else:
        verify_wbank(json.loads(args.out.read_text()))
    print("SG13G2 weight SRAM verified at 10 ns. Expected slow 6 ns failure retained.")


if __name__=="__main__":
    main()
