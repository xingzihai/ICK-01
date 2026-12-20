"""Bit-accurate FP32 reduction and standalone SG13G2 mapped timing checks."""
import argparse
from collections import Counter
from hashlib import sha256
import json
import os
from pathlib import Path
import random
import re
import resource
import subprocess

ROOT=Path(__file__).resolve().parents[1]
BUILD=ROOT/"build/pipe/reduce"
OLD=[ROOT/"rtl"/f"ick_{name}.sv" for name in ("dot_scale","fmul","fadd","reduce")]
NEW=ROOT/"rtl/ick_pipe_reduce.sv"
TB=ROOT/"tests/pipe_reduce_tb.sv"
OPS=ROOT/"tests/pipe_reduce_ops.sv"
OUT=ROOT/"results/pipe_reduce.json"
IVL=ROOT/"build/eda/usr/lib/x86_64-linux-gnu/ivl"
SC=ROOT/"build/silicon/pdk/catalog/ihp-sg13g2/libs.ref/sg13g2_stdcell"
CORNERS={"typ":"typ_1p20V_25C","slow":"slow_1p08V_125C","fast":"fast_1p32V_m40C"}
LIB={k:SC/"lib"/f"sg13g2_stdcell_{c}.lib" for k,c in CORNERS.items()}


def require(cond,msg):
    if not cond:
        raise ValueError(msg)


def digest(f):
    return sha256(f.read_bytes()).hexdigest()


def limit():
    resource.setrlimit(resource.RLIMIT_AS,(1500*1024**2,)*2)


def run(d,log,cmd):
    env=dict(os.environ,PATH=str(ROOT/"build/eda/usr/bin")+":"+os.environ["PATH"],
             OMP_NUM_THREADS="1",OPENBLAS_NUM_THREADS="1")
    with (d/log).open("w") as f:
        p=subprocess.run(cmd,cwd=d,env=env,preexec_fn=limit,stdout=f,stderr=subprocess.STDOUT,timeout=360)
    text=(d/log).read_text()
    if p.returncode:
        raise RuntimeError(f"{d/log}\n{text[-1500:]}")
    return text


def synth(stage):
    from .pe_synth import ABC
    d=BUILD/stage
    d.mkdir(exist_ok=True,parents=True)
    sources=OLD if stage=="old" else [NEW]
    top=sources[-1].stem
    rel=lambda p:'"'+os.path.relpath(p,d)+'"'
    lib=rel(LIB["typ"])
    (d/"map.abc").write_text(ABC+"\n")
    (d/"abc.constr").write_text("set_driving_cell sg13g2_buf_2\nset_load 6.0\n")
    (d/"map.ys").write_text(f"""read_verilog -sv {' '.join(map(rel,sources))}
synth -top {top} -flatten -run :fine
opt -fast -full
memory_map
opt -full
techmap
opt -fast
check -assert
select -assert-none t:$mem_v2
dfflibmap -liberty {lib}
abc -script map.abc -liberty {lib} -constr abc.constr
clean
hilomap -hicell sg13g2_tiehi L_HI -locell sg13g2_tielo L_LO
stat -liberty {lib}
write_json mapped.json
write_verilog -noattr -nohex -nodec -noexpr netlist.v
""")
    run(d,"map.log",["yosys","-s","map.ys"])


def sta(stage):
    d=BUILD/stage
    top=OLD[-1].stem if stage=="old" else NEW.stem
    for key,period in [(c,10) for c in CORNERS]+[("slow",6)]:
        tag=f"{key}_{period}"
        (d/f"{tag}.tcl").write_text(f"""read_liberty "{LIB[key]}"
read_verilog netlist.v
link_design {top}
create_clock -name core -period {period} [get_ports clk]
set_clock_uncertainty -setup 0.20 [get_clocks core]
set_clock_uncertainty -hold 0.06 [get_clocks core]
set ins [get_ports {{rst_n in_valid partials* weight_scale* act_scales* group_index*}}]
set_input_transition 0.12 $ins
set_input_delay -clock core -max 2.0 $ins
set_input_delay -clock core -min 0.4 $ins
set_output_delay -clock core -max 1.0 [all_outputs]
set_output_delay -clock core -min -0.06 [all_outputs]
set_load 0.025 [all_outputs]
check_setup -verbose
report_checks -path_delay min_max -digits 5 -fields {{slew capacitance}}
report_check_types -max_transition -all_violators -digits 5
puts STA_DONE
""")
        run(d,f"{tag}.log",["sta","-no_init","-no_splash","-exit",tag+".tcl"])

SIGN=1<<31
INF=0x7f800000
NAN=0x7fc00000
MASK=(1<<32)-1


def finite_units(word):
    """Signed count of 2^-149 for a finite binary32 number."""
    e=(word>>23)&255
    n=((word&0x7fffff) | (1<<23 if e else 0)) << max(0,e-1)
    return -n if word&SIGN else n


def rounded(n,exponent,negative_zero=False):
    """Round n * 2**exponent once, with unbounded integer arithmetic."""
    sign=SIGN if (n<0 or (not n and negative_zero)) else 0
    if not n:
        return sign
    n=abs(n)
    unit=max(-149,n.bit_length()-24+exponent)
    shift=unit-exponent
    if shift>0:
        mant,rem=divmod(n,1<<shift)
        half=1<<(shift-1)
        mant+=rem>half or (rem==half and (mant&1))
    else:
        mant=n<<(-shift)
    if mant==(1<<24):
        mant>>=1
        unit+=1
    if mant<(1<<23):
        return sign|mant
    if unit>104:
        return sign|INF
    return sign|((unit+150)<<23)|(mant&0x7fffff)


def fadd(a,b):
    x,y=a&~SIGN,b&~SIGN
    if x>INF or y>INF or (x==y==INF and a!=b):
        return NAN
    if x==INF or y==INF:
        return a if x==INF else b
    return rounded(finite_units(a)+finite_units(b),-149,a==b==SIGN)


def fmul(a,b):
    x,y=a&~SIGN,b&~SIGN
    if x>INF or y>INF or {x,y}=={0,INF}:
        return NAN
    if x==INF or y==INF:
        return ((a^b)&SIGN)|INF
    return rounded(finite_units(a)*finite_units(b),-298,(a^b)&SIGN)


def scale(dot,w):
    e=(w>>10)&31
    mant=(w&1023)|(1024 if e else 0)
    return rounded(dot*mant,max(1,e)-25)


def operator_vectors(path):
    rng=random.Random(8423671)
    edge=[0,1,2,3,0x3fffff,0x7ffffe,0x7fffff,0x800000,0x800001,0x800002,
          0x33000000,0x33800000,0x3effffff,0x3f000000,0x3f000001,0x3f7fffff,
          0x3f800000,0x3f800001,0x3f800002,0x3fffffff,0x40000000,0x40000001,
          0x7f7ffffe,0x7f7fffff,INF,INF+1,NAN,0x7fffffff]
    edge+=[x|SIGN for x in edge]
    dots=[0,-1,1,-524288,524288,-1048576,1048575]
    counts=Counter()
    with path.open("w") as f:
        def emit(group,a,b,w=None):
            idx=sum(counts.values())
            d=dots[idx%len(dots)] if idx%8 else rng.randrange(-1048576,1048576)
            w=w if w is not None else rng.randrange(1,0x7c00)
            print(f"{a:08x} {b:08x} {d&0x1fffff:06x} {w:04x} {fadd(a,b):08x} "
                  f"{fmul(a,b):08x} {scale(d,w):08x}",file=f)
            counts[group]+=1
        for a in edge:
            for b in edge:
                emit("edge_pairs",a,b)
        for e in range(255):
            for frac in (0,1,2,0x3fffff,0x7ffffe,0x7fffff):
                a=(e<<23)|frac
                for gap in (0,1,2,3,8,16,23,24,25,26,31,32,80):
                    b=(max(0,e-gap)<<23)|rng.getrandbits(23)
                    emit("exponent_gap",a,b)
                    emit("exponent_gap",b|SIGN,a)
                emit("cancellation",a,(max(0,a-1))|SIGN)
                emit("cancellation",a,(a+1)|SIGN)
        for w in range(1,0x7c00):
            emit("all_positive_finite_fp16",rng.getrandbits(32),rng.getrandbits(32),w)
        for _ in range(50000):
            emit("random",rng.getrandbits(32),rng.getrandbits(32))
    return dict(counts)


def bench(d,tb,sources,tag):
    binary=tag+".vvp"
    run(d,tag+".compile",["iverilog",*(["-B"+str(IVL)] if IVL.exists() else []),
        "-g2012","-s",tb.stem,"-o",binary,*sources,tb])
    return run(d,tag+".sim",["vvp","-N",*(["-M"+str(IVL)] if IVL.exists() else []),binary])

PROOF=ROOT/"tests/pipe_reduce_add_proof.sv"


def prove_adder():
    proof="; ".join([
        f'read_verilog -sv "{OLD[2]}" "{NEW}" "{PROOF}"',
        "prep -top pipe_reduce_add_proof -flatten",
        "opt -full","check -assert",
        "sat -seq 5 -prove-skip 4 -prove ok 1 -timeout 60 -verify"])
    log=run(BUILD,"prove.log",["yosys","-p",proof])
    require("SAT proof finished - no model found: SUCCESS!" in log,"adder equivalence")
    return dict(reference=OLD[2].stem,cut_count=4,full_rate_equivalence=True)


def trace(path,latency,short):
    # Independent sequential accumulator. Only interface-visible writes are
    # delayed. No borrowed RTL metadata, issue counters or arithmetic paths.
    rng=random.Random(415777)
    due={}
    observed=[0]*4
    acc=[0]*4
    known=free=cycle=0
    counters=Counter(groups=0,rows=0,errors=0,negative_zero=0,stalls=0,resets=0,
                     close_groups=0,nominal_groups=0)
    previous=None
    def packed(words):
        return sum((x&MASK)<<(32*i) for i,x in enumerate(words))
    def step(group=None,rst=True):
        nonlocal known,free,cycle,previous
        valid=group is not None
        idx,sw,dots,acts=group or (31,0xffff,[0x55555555]*4,[0xffffffff]*4)
        ready=bool(rst and cycle>=free)
        if not rst:
            due.clear()
            known=0
            free=cycle+1
            previous=None
            counters["resets"]+=1
        elif ready and valid:
            if previous is not None:
                counters["close_groups"]+=cycle-previous==5
                counters["nominal_groups"]+=cycle-previous==8
            previous=cycle
            free=cycle+5
            counters["groups"]+=1
            for lane,(dot,sa) in enumerate(zip(dots,acts)):
                product=fmul(scale(dot,sw),sa)
                acc[lane]=product if idx==0 else fadd(acc[lane],product)
                t=cycle+latency+lane
                require(t not in due,"commit collision")
                due[t]=(lane,acc[lane],idx==31 and lane==3)
        elif valid:
            counters["stalls"]+=1
        output=error=False
        if cycle in due:
            lane,word,last=due.pop(cycle)
            observed[lane]=word
            known|=1<<lane
            error=(word&INF)==INF
            output=last and not error
            counters["negative_zero"]+=word==SIGN
            counters["errors"]+=error
            counters["rows"]+=output
        print(int(rst),int(valid),f"{idx:x}",f"{sw:04x}",f"{packed(dots):032x}",f"{packed(acts):032x}",
              int(ready),int(output),int(error),f"{known:x}",f"{packed(observed):032x}",file=f)
        cycle+=1
        return ready and valid

    with path.open("w") as f:
        step(rst=False)
        # Sweep reset across every pipeline position, including partial retirement.
        for delay in range(1,21):
            step((0,0x7bff,[524288,-524288,0,1],[INF-1]*4))
            for _ in range(delay-1):
                step()
            step(rst=False)
        for row in range(8 if short else 64):
            for idx in range(32):
                sw=rng.randint(0x2800,0x4800)
                dots=[rng.randint(-524288,524288) for _ in range(4)]
                acts=[rng.randrange(0x30000000,0x46000000) for _ in range(4)]
                if row==0:
                    # The first lane stays -0. Lanes 1 and 2 repeatedly cancel.
                    sw=1
                    dots=[-1,524288*(-1)**idx,524288*(-1)**(idx+1),0]
                    acts=[1,0x3f800000,0x3f800000,1]
                elif row==1:
                    sw=0x7bff
                    dots=[-524288,0,524288,524288]
                    acts=[INF-1,1,INF-1,INF-1]
                elif row==2:
                    sw=0x3c00
                    dots=[1,1,-1,-1] if idx==0 else [1,-1,1,-1]
                    acts=[0x3f800000]*4 if idx==0 else [0x33800000]*4
                elif row%7==3:
                    sw=rng.randint(1,0x7bff)
                    acts=[rng.randint(1,INF-1) for _ in range(4)]
                command=(idx,sw,dots,acts)
                while not step(command):
                    pass
                gap=(5,8,rng.randint(5,19))[row%3]
                if gap>5:
                    for _ in range(gap-1):
                        step()
        for _ in range(21):
            step()
        require(not due,"did not drain")
    counters["cycles"]=cycle
    return dict(counters)


def functional(stage,gate=False):
    d=BUILD/(stage if not gate else "gate")
    d.mkdir(parents=True,exist_ok=True)
    counts=trace(d/"cycles.hex",3 if stage=="old" else 15,gate)
    if gate:
        # Preserve the standard-cell UDP. Explicitly connect zero-delay inputs
        # that Icarus cannot drive from a specify $setuphold statement.
        model=(SC/"verilog/sg13g2_stdcell.v").read_text()
        model=re.sub(r"\bspecify\b.*?\bendspecify\b","",model,flags=re.S)
        model=re.sub(r"wire delayed_[^;]*;",lambda m:m[0]+"\n"+"\n".join(
            f"assign delayed_{v} = {v};" for v in re.findall(r"delayed_(\w+)",m[0])),model)
        (d/"functional.v").write_text(model)
        src=[SC/"verilog/sg13g2_udp.v","functional.v",BUILD/"new/netlist.v"]
    else:
        src=["-DLEGACY",*OLD] if stage=="old" else [NEW]
    text=bench(d,TB,src,"trace")
    require("REDUCE_OK "+" ".join(f"{k}={counts[k]}" for k in ("cycles","groups","rows","errors")) in text,
            "trace mismatch")
    return dict(**counts,trace_sha256=digest(d/"cycles.hex"))

SCHEDULE=ROOT/"tests/pipe_reduce_schedule.sv"


def prove_schedule():
    setup=[
        f'read_verilog -sv "{NEW}"',
        "select -assert-count 3 ick_pipe_reduce/t:ick_pipe_*",
        "delete ick_pipe_reduce/t:ick_pipe_*",
        "expose -input ick_pipe_reduce/w:next_sum",
        "expose "+" ".join("ick_pipe_reduce/w:"+s for s in
            ("v","ids","lane","issuing","first","last","first_group","last_group")),
        f'read_verilog -sv "{SCHEDULE}"',
        "prep -top pipe_reduce_schedule -flatten","opt -full","check -assert"]
    log=run(BUILD,"schedule.log",["yosys","-p","; ".join(setup+[
        "sat -seq 1 -tempinduct -maxsteps 3 -prove ok 1 -verify -show-inputs -show-outputs",
        "sat -seq 21 -set-at 1 rst_n 0 -set-at 2 rst_n 1 -set-at 2 in_valid 1 "
        "-set-at 2 group_index 31 -set-at 21 dut.row_valid 1 -show-inputs"])])
    require("Induction step proven: SUCCESS!" in log and "SAT solving finished - model found:" in log,
            "missing scheduling proof or witness")
    return dict(inductive=True,after_synchronous_reset=True,unconstrained_commit_data=True,
                witness_row_valid=True)

LOCK=ROOT/"configs/sg13g2.json"
STAGES={"old":(1,1,1),"new":(5,5,5)}


def sources():
    files=[*OLD,NEW,TB,OPS,PROOF,SCHEDULE,Path(__file__).resolve(),LOCK,ROOT/"tools/pe_synth.py"]
    return {str(f.relative_to(ROOT)):digest(f) for f in files}


def summarize_mapping(stage):
    d=BUILD/stage
    top=NEW.stem if stage=="new" else OLD[-1].stem
    mod=json.loads((d/"mapped.json").read_text())["modules"][top]
    counts=Counter(c["type"] for c in mod["cells"].values())
    require(all(k.startswith("sg13g2_") for k in counts),"unmapped cells")
    log=(d/"map.log").read_text()
    area=float(re.findall(r"Chip area for module .*?:\s*([.\d]+)",log)[-1])
    netlist=(d/"netlist.v").read_text()
    names={instance:q.replace(chr(92),"").replace(" ","") for instance,q in
           re.findall(r"sg13g2_dfrbpq_\d+ (\S+) \(\n[^\n]+\n[^\n]+\n\s+.Q\((.+?)\),",netlist)}
    timing={}
    for tag in ("typ_10","slow_10","fast_10","slow_6"):
        log=(d/f"{tag}.log").read_text()
        require("STA_DONE" in log and not re.search(r"Error:|Warning:",log),"STA error or coverage warning")
        paths=re.findall(r"Startpoint: (\S+).*?Endpoint: (\S+).*?Path Type: (max|min).*?"
                         r"([-.\d]+)\s+slack \((?:MET|VIOLATED)\)",log,re.S)
        require(len(paths)==2,"missing path")
        t={"transition_violations":len(re.findall(r"\(VIOLATED\)",log.split("slack (")[-1]))}
        for start,end,delay,slack in paths:
            t["setup" if delay=="max" else "hold"]=dict(
                start=names.get(start,start),end=names.get(end,end),slack_ns=float(slack))
        timing[tag]=t
    return dict(stages=list(STAGES[stage]),lane0_write=sum(STAGES[stage]),row_valid=sum(STAGES[stage])+3,
                min_group_spacing=5,area_um2=area,cells=sum(counts.values()),
                registers=sum(v for k,v in counts.items() if k.startswith("sg13g2_dfrbpq_")),
                by_cell=dict(sorted(counts.items())),sta=timing,netlist_sha256=digest(d/"netlist.v"))


def build():
    from .silicon_pdk import check
    check()
    BUILD.mkdir(parents=True,exist_ok=True)
    meta=dict(schema=1,sources=sources(),pdk_commit=json.loads(LOCK.read_text())["commit"],
              scope="ideal clock, SG13G2 standard cells, no placement or wire parasitics",
              clock_uncertainty_setup_hold_ns=[0.2,0.06],output_load_fF=25,
              input_max_min_ns=[2.0,0.4],output_max_min_ns=[1.0,-0.06],
              adder_proof=prove_adder(),schedule_proof=prove_schedule())
    vector_path=BUILD/"operators.hex"
    categories=operator_vectors(vector_path)
    text=bench(BUILD,OPS,[*OLD[:3],NEW],"operators")
    require(f"OPS_OK vectors={sum(categories.values())}" in text,"operator test incomplete")
    meta["operators"]=dict(by_category=categories,vectors_per_operator=sum(categories.values()),
                           vector_sha256=digest(vector_path),rtl_implementations=2)
    for stage in STAGES:
        synth(stage)
        sta(stage)
        meta[stage]=summarize_mapping(stage)
        meta[stage]["rtl_trace"]=functional(stage)
    meta["new"]["gate_trace"]=functional("new",True)
    return meta


def verify_reduce(r):
    require(r["schema"]==1 and r["sources"]==sources() and r["pdk_commit"]==json.loads(LOCK.read_text())["commit"],
            "reducer input drift")
    require(r["adder_proof"]==dict(reference="ick_fadd",cut_count=4,full_rate_equivalence=True) and
            r["schedule_proof"]==dict(inductive=True,after_synchronous_reset=True,
                                     unconstrained_commit_data=True,witness_row_valid=True),"proof coverage")
    op=r["operators"]
    require(sum(op["by_category"].values())==op["vectors_per_operator"]==127719 and
            op["by_category"]["all_positive_finite_fp16"]==31743 and
            op["rtl_implementations"]==2,"operator coverage")
    require(r["clock_uncertainty_setup_hold_ns"]==[0.2,0.06] and r["output_load_fF"]==25 and
            r["input_max_min_ns"]==[2.0,0.4] and r["output_max_min_ns"]==[1.0,-0.06],"STA constraints")
    for stage,depths in STAGES.items():
        rec=r[stage]
        require(rec["stages"]==list(depths) and rec["lane0_write"]==sum(depths) and
                rec["row_valid"]==sum(depths)+3 and rec["min_group_spacing"]==5,"latency")
        require(sum(rec["by_cell"].values())==rec["cells"] and rec["registers"]==
                sum(v for k,v in rec["by_cell"].items() if k.startswith("sg13g2_dfrbpq_")),"mapped cell counts")
        for tag in ("typ_10","slow_10","fast_10","slow_6"):
            sta_row=rec["sta"][tag]
            require(sta_row["transition_violations"]==0 and sta_row["hold"]["slack_ns"]>=0 and
                    (sta_row["setup"]["slack_ns"]>=0)==(stage=="new" and tag!="slow_6"),"STA assumptions")
        require(abs(rec["sta"]["slow_6"]["setup"]["slack_ns"]+4-
                    rec["sta"]["slow_10"]["setup"]["slack_ns"])<0.0001,"load/period mismatch")
        tr=rec["rtl_trace"]
        require(tr["cycles"]==17331 and tr["groups"]==2068 and tr["resets"]==21 and tr["negative_zero"]==32 and
                tr["rows"]==54 and tr["close_groups"]==737 and tr["nominal_groups"]==717 and
                tr["stalls"]==2948 and tr["errors"]==(845 if stage=="new" else 881),"trace coverage")
    gate=r["new"]["gate_trace"]
    require(gate["cycles"]==2277 and gate["groups"]==276 and gate["rows"]==6 and gate["errors"]==175
            and gate["negative_zero"]==32 and gate["resets"]==21,"gate replay")
    require(0<r["old"]["area_um2"]<r["new"]["area_um2"],"missing implementation cost")
    return True


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    mode=parser.add_mutually_exclusive_group()
    mode.add_argument("--run",action="store_true",help="run simulation, SAT, Yosys and STA")
    mode.add_argument("--check",action="store_true",help="offline evidence check (default)")
    parser.add_argument("--out",type=Path,default=OUT)
    args=parser.parse_args()
    if args.run:
        data=build()
        verify_reduce(data)
        args.out.write_text(json.dumps(data,indent=2,allow_nan=False)+"\n")
    else:
        verify_reduce(json.loads(args.out.read_text()))
    print("FP32 reducer regression passed. Slow-corner 6 ns timing miss retained.")


if __name__=="__main__":
    main()
