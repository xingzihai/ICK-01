"""Global-route PE power sensitivity, with an independent settled-net replay."""
import argparse
from collections import Counter
from graphlib import TopologicalSorter
from hashlib import sha256
from itertools import product
import json
from pathlib import Path
import re
import subprocess

from .pipe_reduce import ROOT, LIB, LOCK, run, require, digest

BUILD=ROOT/"build/pipe/energy"
DESIGNS={"silicon":ROOT/"build/silicon/pe","pipe":ROOT/"build/pipe/pe"}
FIXTURE=ROOT/"build/projection/real.npz"
TCL=ROOT/"constraints/pipe_energy.tcl"
CPP=ROOT/"tools/projection_activity.cpp"
OUT=ROOT/"results/pipe_energy.json"
OR=ROOT/"build/physical07/local"
RC=ROOT/"build/silicon/pdk/setRC.tcl"
PROFILES=("0.1","0.3","0.5","inputs","inputs_20")
SAMPLES=tuple(range(24))
MAC=4*4096*16
PORTS="rst_n out_ready in_valid in_seq in_epoch in_last act_scales weight_scale acts weights".split()
WIDTHS=(1,1,1,12,32,1,128,16,512,96)
OUT_PORTS="fault in_ready out_valid out_row out_epoch out_last out_data".split()


def load_fixture():
    from .projection import packets, read_real, reference
    data={k:v[list(SAMPLES)] for k,v in read_real(FIXTURE).items()}
    return [f"{int(p,16):0752b}" for p in packets(data)],reference(data)


def transfer(word,j,epoch):
    return "111"+f"{j:012b}{epoch:032b}{int(j==4095)}"+word


def write_vcd(words):
    # Same active ingress beats on both designs. No internal nodes are
    # supplied to OpenSTA. The settled graph checks those separately.
    path=BUILD/"inputs.vcd"
    with path.open("w") as f:
        print("$timescale 1ns $end\n$scope module replay $end\n$scope module dut $end",file=f)
        for i,(key,n) in enumerate(zip(["clk",*PORTS],[1,*WIDTHS])):
            bits=f" [{n-1}:0]" if n>1 else ""
            print(f"$var wire {n} v{i} {key}{bits} $end", file=f)
        print("$upscope $end\n$upscope $end\n$enddefinitions $end",file=f)
        for j,word in enumerate(words[:4096]):
            print(f"#{10*j}\n0v0",file=f)
            packet=transfer(word,j,0xab810001)
            offset=0
            for i,n in enumerate(WIDTHS,1):
                bits=packet[offset:offset+n]
                print(f"{bits}v{i}" if n==1 else f"b{bits} v{i}",file=f)
                offset+=n
            print(f"#{10*j+5}\n1v0",file=f)
        print("#40960\n0v0",file=f)
    (BUILD/"inputs_20.vcd").write_text(re.sub(r"^#(\d+)",lambda m:"#"+str(int(m[1])*2),
                                                path.read_text(),flags=re.M))
    return path


def road(key,openroad,profiles=PROFILES):
    import os
    d=BUILD/key
    d.mkdir(parents=True,exist_ok=True)
    env=dict(os.environ,OMP_NUM_THREADS="1",OPENBLAS_NUM_THREADS="1",MALLOC_ARENA_MAX="1",
             POWER_DB=str(DESIGNS[key]/"global.odb"),POWER_LIB=str(LIB["typ"]),POWER_RC=str(RC))
    env["LD_LIBRARY_PATH"]=":".join(filter(None,[str(OR/"opt/or-tools/lib"),
        str(OR/"usr/lib/x86_64-linux-gnu"),env.get("LD_LIBRARY_PATH")]))
    from .pipe_reduce import limit
    for profile in profiles:
        print("OpenROAD",key,profile,flush=True)
        with (d/f"{profile}.log").open("w") as f:
            subprocess.run([openroad,"-threads","1","-no_init","-no_splash","-exit",TCL],
                cwd=d,env=dict(env,POWER_PROFILE=profile),preexec_fn=limit,timeout=180,
                stdout=f,stderr=subprocess.STDOUT,check=True)


def truth(function,names):
    # Boolean subset of the pinned Liberty. Parse &, |, ^ and inversion in
    # precedence order, using conservative three-valued gate semantics.
    tokens=re.findall(r"[A-Za-z_]\w*|[!+*^()01]",function)
    require("".join(tokens)==function,"unsupported Liberty function")
    stream=iter(tokens)
    token=next(stream,None)
    def expr(level):
        nonlocal token
        if level==3:
            name=token
            token=next(stream,None)
            if name=="(":
                node=expr(0)
                require(token==")","Liberty parentheses")
                token=next(stream,None)
                return node
            if name=="!":
                return ("!",expr(3))
            require(name in names or name in {"0","1"},f"unknown Liberty operand {name}")
            return name
        node=expr(level+1)
        while token=="+^*"[level]:
            op=token
            token=next(stream,None)
            node=(op,node,expr(level+1))
        return node
    root=expr(0)
    require(token is None,"trailing Liberty token")

    def evaluate(node,bits):
        if isinstance(node,str):
            return int(node) if node in ("0","1") else bits[names.index(node)]
        a=evaluate(node[1],bits)
        if node[0]=="!":
            return 2 if a==2 else 1-a
        b=evaluate(node[2],bits)
        if node[0]=="*" and 0 in (a,b):
            return 0
        if node[0]=="+" and 1 in (a,b):
            return 1
        if 2 in (a,b):
            return 2
        return {"*":a&b,"+":a|b,"^":a^b}[node[0]]
    return "".join(str(evaluate(root,bits)) for bits in product(range(3),repeat=len(names)))


def primitive_tables(required_cells):
    definitions={}
    for section in LIB["typ"].read_text().split("\n  cell (")[1:]:
        name=section.split(")",1)[0]
        if name not in required_cells:
            continue
        pins=section.split("\n    pin (")[1:]
        inputs=[p.split(")",1)[0] for p in pins if 'direction : "input"' in p]
        output,=[p for p in pins if 'direction : "output"' in p]
        function=re.search(r'function\s*:\s*"([^"]+)"',output)[1]
        if name.startswith("sg13g2_dfrbpq_"):
            require(function=="IQ" and set(inputs)=={"D","CLK","RESET_B"} and
                    'clocked_on : "CLK"' in section and 'next_state : "D"' in section and
                    'clear : "!RESET_B"' in section,"unsupported flip-flop")
            continue
        require(len(inputs)<=6,"truth table too wide")
        definitions[name]=(inputs,output.split(")",1)[0],truth(function,inputs))
    return definitions


def prepare_circuit(key):
    d=BUILD/key
    mod=json.loads((d/"cells.json").read_text())["modules"]["ick_projection"]
    cells=mod["cells"]
    table=primitive_tables({c["type"] for c in cells.values()})
    order={k:i for i,k in enumerate(table)}
    def bus(names):
        return [bit for name in names for bit in reversed(mod["ports"][name]["bits"])]
    ins=bus(PORTS)
    outs=bus(OUT_PORTS)
    ck,=bus(["clk"])
    require(len(ins)==800 and len(outs)==171,"interface width")
    alias={}
    for k,v in mod["netnames"].items():
        for j,b in enumerate(v["bits"]):
            name=k if len(v["bits"])==1 else f'{k}[{v.get("offset",0)+j}]'
            alias[name]=b
    drivers={}
    gates={}
    registers=[]
    reset=set()
    clock_sinks=set()
    dummy=[]
    for cell in cells.values():
        name=cell["type"]
        con={p:b[0] for p,b in cell["connections"].items()}
        if name.startswith("sg13g2_dfrbpq_"):
            registers.append((con["D"],con["Q"]))
            reset.add(con["RESET_B"])
            clock_sinks.add(con["CLK"])
            out=con["Q"]
        else:
            inputs,output,_=table[name]
            if output not in con:
                require(name.startswith(("sg13g2_buf_","sg13g2_inv_")),"unexpected unconnected output")
                dummy.append(con["A"])
                continue
            out=con[output]
            gates[out]=(order[name],[con[pin] for pin in inputs])
        require(out not in drivers,"multiple drivers")
        drivers[out]=name
    require(all(drivers[pin]=="sg13g2_tiehi" for pin in reset),"runtime asynchronous reset")
    clocks={ck}
    ordered=list(TopologicalSorter({y:v for y,(_,v) in gates.items()}).static_order())
    for y in ordered:
        if y not in gates:
            continue
        sources=gates[y][1]
        if clocks.intersection(sources):
            require(len(sources)==1 and drivers[y].startswith(("sg13g2_buf_","sg13g2_dlygate")),
                    "inverting or gated clock path")
            clocks.add(y)
    require(clock_sinks<=clocks and set(dummy)<=clocks,"unverified clock sinks")
    nodes=set(drivers)|set(ins)|{ck}
    require(set(ordered)<=nodes and set(outs)<=nodes and all(d in nodes for d,_ in registers),
            "undriven data net")
    caps={}
    for line in (d/"caps.tsv").read_text().splitlines():
        name,pin,wire,total=line.split("\t")
        values=[float(v)*1e15 for v in (pin,wire,total)]
        b=alias[name]
        if b not in nodes:
            require(values==[0,0,0],"unmapped loaded net")
            continue
        require(b not in caps and min(values)>=0 and abs(sum(values[:2])-values[2])<1e-3,"net capacitance")
        caps[b]=values
    require(set(caps)==nodes,"missing physical loads")
    # Only positive-edge, permanently enabled flops are present. clk is
    # held low in the data DAG. Every clock net is charged once per cycle.
    width=max(nodes)+1
    with (d/"circuit").open("w") as f:
        print(width+len(registers),len(SAMPLES)+1,len(table),len(gates),len(registers),len(ins)+1,len(outs),file=f)
        for _,_,func in table.values():
            print(func,file=f)
        for y in ordered:
            if y in gates:
                idx,bits=gates[y]
                print(y,idx,len(bits),*bits,file=f)
        for i,(din,q) in enumerate(registers):
            print(din,q,width+i,file=f)
        print(ck,*ins,file=f)
        print(*outs,file=f)
    return caps,clocks,set(ins),set(outs),{q for _,q in registers},len(dummy),ck


def stimulus(d,key,words,expected):
    idle=9 if key=="silicon" else 23
    off="-"*165
    cycles=Counter()
    with (d/"vectors").open("w") as f:
        def tick(phase,src,dst):
            print(phase,"0"+src,dst,file=f)
            cycles[phase]+=1
        def rest(n,phase=-1):
            for _ in range(n):
                tick(phase,"110"+"0"*797,"000010"+off)
        def frame(sample,phase,epoch):
            for j in range(4096):
                packet=transfer(words[4096*sample+j],j,epoch)
                tick(phase,packet,"000010"+off)
            for _ in range(idle):
                tick(phase,"110"+packet[3:],"000000"+off)
            for row,word in enumerate(expected[sample].T):
                output=int.from_bytes(word.tobytes(),"little")
                tick(phase,"110"+packet[3:],f"000001{row:04b}{epoch:032b}{int(row==15)}{output:0128b}")
        for _ in range(3):
            tick(-1,"0"*800,"-"*171)
        frame(2,-1,0xab810000)
        rest(12)
        for idx,window in enumerate((0,2,1,*range(3,len(SAMPLES)))):
            frame(window,window,0xab810001+idx)
            rest(12)
        rest(256,len(SAMPLES))
    return cycles


def measured(key,graph,cycles):
    d=BUILD/key
    caps,clocks,ins,outs,ff,dummy,root=graph
    clocks=set(clocks)
    require(not (clocks & (ins|outs|ff)) and ins.isdisjoint(outs),"role overlap")
    phases=tuple(f"qwen_window_{i}" for i in SAMPLES)+("idle_held",)
    bins=[Counter() for _ in phases]
    names=("external_input","clock_root","clock_tree","register_output","logic_output")
    with (d/"counts").open() as f:
        require(int(next(f))==sum(cycles.values()),"short replay")
        for line in f:
            p,b,r,fall,x=map(int,line.split())
            if b not in caps:
                continue
            require(not x and b not in clocks,"unknown after warm-up or clock activity in data graph")
            item=bins[p]
            role="external_input" if b in ins else "register_output" if b in ff else "logic_output"
            item["data_rises"]+=r
            item["data_falls"]+=fall
            item["register_edges"]+=(r+fall) if b in ff else 0
            item["output_edges"]+=(r+fall) if b in outs else 0
            item[role]+=r*caps[b][2]
            item["pin"]+=r*caps[b][0]
            item["wire"]+=r*caps[b][1]
    require(root in clocks,"missing root clock")
    # The STA totals include the input-driving load. Separate it from the PE cost.
    records={}
    for i,phase in enumerate(phases):
        item=bins[i]
        n=cycles[i]
        for b in clocks:
            item["clock_root" if b==root else "clock_tree"]+=n*caps[b][2]
            item["pin"]+=n*caps[b][0]
            item["wire"]+=n*caps[b][1]
        total=sum(item[k] for k in names)
        require(abs(item["pin"]+item["wire"]-total)<total*1e-5,"cap balance")
        local=total-item["external_input"]-item["clock_root"]
        records[phase]=dict(cycles=n,register_edges=item["register_edges"],
            output_edges=item["output_edges"],data_rises=item["data_rises"],data_falls=item["data_falls"],
            charging_pJ_cycle={k:round(item[k]*1.44/1000/n,6) for k in (*names,"pin","wire")},
            total_charging_pJ_cycle=round(total*1.44/1000/n,6),
            local_charging_pJ_cycle=round(local*1.44/1000/n,6),
            local_charging_nJ=round(local*1.44/1e6,6),
            local_charging_fJ_MAC=round(local*1.44/MAC,6) if i<len(SAMPLES) else None)
    return dict(net_count=len(caps),clock_nets=len(clocks),register_count=len(ff),dummy_clock_loads=dummy,
                phases=records)


def gate_budget(key,graph,cycles):
    # Count actual CLK sinks for every bit in the 16x128 results memory.
    # Read nominal and maximum rising CLK pin caps directly from the TT Liberty.
    d=BUILD/key
    mod=json.loads((d/"cells.json").read_text())["modules"]["ick_projection"]
    outputs={q:i for i in range(16) for q in mod["netnames"][f"results[{i}]"]["bits"]}
    require(len(outputs)==2048,"incomplete results bank")
    leaves={}
    types=Counter()
    n=0
    for cell in mod["cells"].values():
        if not cell["type"].startswith("sg13g2_dfrbpq_"):
            continue
        pins=cell["connections"]
        q=pins["Q"][0]
        clock=pins["CLK"][0]
        row=outputs.get(q,-1)
        leaves.setdefault(clock,Counter())[row]+=1
        if row>=0:
            n+=1
            types[cell["type"]]+=1
    require(n==2048 and types=={"sg13g2_dfrbpq_1":2048},"unexpected output register type")
    lib=LIB["typ"].read_text().split("cell (sg13g2_dfrbpq_1)")[1].split("pin (CLK)")[1].split("pin (")[0]
    nominal=1000*float(re.search(r"\bcapacitance\s*:\s*([\d.]+)",lib)[1])
    upper=1000*float(re.search(r"rise_capacitance_range\s*\([.\d]+,\s*([.\d]+)",lib)[1])
    result_leaves=[v for v in leaves.values() if any(i>=0 for i in v)]
    # A clock leaf driving only result flops must match the aggregate STA load.
    # Count only exact matches since some leaves also drive CTS balance cells.
    matching=sum(1 for net,v in leaves.items() if -1 not in v and
                 abs(graph[0][net][0]-sum(v.values())*upper)<0.001)
    require(matching>0,"CLK leaf cap sanity check")
    return dict(rows=16,bits_per_row=128,cell_types=dict(types),clock_leaves=len(result_leaves),
                mixed_leaves=sum(len(v)>1 for v in result_leaves),
                leaves_with_non_result_flops=sum(-1 in v for v in result_leaves),
                exact_load_leaf_matches=matching,
                nominal_pin_fF=round(nominal,6),max_pin_fF=round(upper,6),
                suppressed_edges=2048*(cycles-1),
                nominal_saved_pin_nJ=round(2048*(cycles-1)*nominal*1.44/1e6,6),
                max_saved_pin_nJ=round(2048*(cycles-1)*upper*1.44/1e6,6))


def reports(d):
    result={}
    for tag in PROFILES:
        log=(d/f"{tag}.log").read_text()
        require("ENERGY_DONE" in log and "Error:" not in log,"incomplete report_power")
        setup,hold=map(float,re.findall(r"worst slack ([-.\d]+)",log))
        lines=(d/f"{tag}.power").read_text().splitlines()
        values={}
        for row in lines:
            fields=row.split()
            if fields and fields[0] in ("Sequential","Combinational","Clock","Total"):
                values[fields[0]]={k:round(float(v)*1e3,8) for k,v in
                    zip(("internal","switching","leakage","total"),fields[1:5])}
        result[tag]=dict(period_ns=20 if tag=="inputs_20" else 10,setup_slack_ns=setup,hold_slack_ns=hold,
                         annotated_inputs=int(re.search(r"Annotated (\d+) pin",log)[1]) if "inputs" in tag else 0,
                         power_mW=values)
    return result


def summarize(key,activity,gate,power):
    active=[activity["phases"][f"qwen_window_{i}"] for i in SAMPLES]
    n=active[0]["cycles"]
    total=sum(p["local_charging_nJ"] for p in active)/len(active)
    clock=active[0]["charging_pJ_cycle"]["clock_tree"]*n/1000
    return dict(mean_local_nJ=round(total,6),min_local_nJ=min(p["local_charging_nJ"] for p in active),
                max_local_nJ=max(p["local_charging_nJ"] for p in active),
                mean_local_fJ_MAC=round(total*1e6/MAC,6),
                mean_register_edges=round(sum(p["register_edges"] for p in active)/len(active),3),
                clock_nJ=round(clock,6),clock_percent=round(clock/total*100,5),
                pin_gate_max_percent=round(gate["max_saved_pin_nJ"]/total*100,5),
                power_clock_switching_pJ=round(power["inputs"]["power_mW"]["Clock"]["switching"]*10,6))


def sources():
    files=[Path(__file__).resolve(),TCL,CPP,LOCK,ROOT/"tools/projection.py",ROOT/"tools/pipe_reduce.py",
           ROOT/"results/projection_fixtures.json",ROOT/"rtl/ick_projection.sv",
           ROOT/"rtl/ick_pipe_projection.sv",ROOT/"rtl/ick_pipe_reduce.sv"]
    return {str(f.relative_to(ROOT)):digest(f) for f in files}


def replay(key,graph,cycles):
    from .pipe_reduce import limit
    d=BUILD/key
    with (d/"vectors").open() as fi,(d/"counts").open("w") as fo:
        subprocess.run([BUILD/"sim"],cwd=d,stdin=fi,stdout=fo,check=True,timeout=480,preexec_fn=limit)
    return measured(key,graph,cycles)


def build(openroad,reuse=False):
    from .silicon_pdk import check
    check()
    BUILD.mkdir(parents=True,exist_ok=True)
    words,expected=load_fixture()
    vcd=write_vcd(words)
    if not reuse:
        run(BUILD,"compile.log",["g++","-std=c++17","-O3",CPP,"-o","sim"])
    r=dict(schema=1,sources=sources(),pdk_commit=json.loads(LOCK.read_text())["commit"],
           fixture_sha256=digest(FIXTURE),active_input_vcd_sha256=digest(vcd),
           expected_fp32_sha256=sha256(expected.tobytes()).hexdigest(),samples=list(SAMPLES),
           mac_per_tile=MAC,voltage=1.20,
           scope="TT global-route PE load charging only. No glitch, leakage, internal, feeder or SRAM cost.",
           raw_power_limitation="OpenSTA input-only propagation reports zero sequential switching; unsuitable for total power.",
           designs={})
    for key,origin in DESIGNS.items():
        d=BUILD/key
        artifacts={f:digest(origin/f) for f in ("global.odb","post.v")}
        if not reuse:
            road(key,openroad)
            run(d,"yosys.log",["yosys","-q","-p",f'read_liberty -lib "{LIB["typ"]}"; '
                f'read_verilog "{origin}/post.v"; hierarchy -check -top ick_projection; write_json cells.json'])
        graph=prepare_circuit(key)
        cycles=stimulus(d,key,words,expected)
        activity=measured(key,graph,cycles) if reuse else replay(key,graph,cycles)
        gate=gate_budget(key,graph,cycles[0])
        power=reports(d)
        summary=summarize(key,activity,gate,power)
        require(artifacts=={f:digest(origin/f) for f in artifacts},"PE changed during analysis")
        r["designs"][key]=dict(artifacts=artifacts,activity=activity,ideal_row_gate=gate,raw=power,summary=summary,
                               vector_sha256=digest(d/"vectors"),counts_sha256=digest(d/"counts"))
        print(key,summary,flush=True)
    old,new=[r["designs"][k]["summary"] for k in DESIGNS]
    delta=new["mean_local_nJ"]-old["mean_local_nJ"]
    r["delta"]=dict(mean_local_nJ=round(delta,6),percent=round(delta/old["mean_local_nJ"]*100,5),
                    clock_contribution_percent=round((new["clock_nJ"]-old["clock_nJ"])/delta*100,5))
    return r


def close(a,b,tol=0.00003):
    require(abs(a-b)<tol,f"energy mismatch {a} / {b}")


def verify_energy(r):
    manifest=json.loads((ROOT/"results/projection_fixtures.json").read_text())
    require(r["schema"]==1 and r["sources"]==sources() and
            r["pdk_commit"]==json.loads(LOCK.read_text())["commit"],"energy source drift")
    require(r["fixture_sha256"]==manifest["npz_sha256"] and
            r["expected_fp32_sha256"]==manifest["output_fp32_sha256"] and
            r["samples"]==list(SAMPLES) and r["mac_per_tile"]==MAC and r["voltage"]==1.20,"fixture")
    output_edges=[]
    for key,reg,net,period in (("silicon",3049,42800,4121),("pipe",5381,53865,4135)):
        record=r["designs"][key]
        power=record["raw"]
        activity=record["activity"]
        gate=record["ideal_row_gate"]
        require(activity["net_count"]==net and activity["register_count"]==reg and
                len(activity["phases"])==len(SAMPLES)+1,"netlist coverage")
        summary=summarize(key,activity,gate,power)
        require(summary==record["summary"],"PE aggregate")
        for tag in PROFILES:
            v=power[tag]
            require(v["period_ns"]==(20 if tag=="inputs_20" else 10) and
                    v["annotated_inputs"]==(801 if tag.startswith("inputs") else 0),"power activity")
            require(v["hold_slack_ns"]>0 and
                    (v["setup_slack_ns"]<0)==(key=="silicon" and v["period_ns"]==10),
                    "expected timing status")
            groups=v["power_mW"]
            close(groups["Sequential"]["switching"],0)
            close(groups["Clock"]["switching"]*v["period_ns"],summary["power_clock_switching_pJ"])
            for g in groups.values():
                close(g["internal"]+g["switching"]+g["leakage"],g["total"],0.001)
            close(sum(groups[k]["total"] for k in ("Clock","Combinational","Sequential")),
                  groups["Total"]["total"],groups["Total"]["total"]*4e-5)
        q=[]
        for i in (*SAMPLES,None):
            p=activity["phases"]["idle_held" if i is None else f"qwen_window_{i}"]
            c=p["charging_pJ_cycle"]
            close(c["clock_tree"],summary["power_clock_switching_pJ"],0.0001)
            close(c["pin"]+c["wire"],p["total_charging_pJ_cycle"],0.0005)
            close(c["clock_tree"]+c["register_output"]+c["logic_output"],p["local_charging_pJ_cycle"])
            close(c["external_input"]+c["clock_root"]+p["local_charging_pJ_cycle"],p["total_charging_pJ_cycle"])
            close(p["local_charging_pJ_cycle"]*p["cycles"]/1000,p["local_charging_nJ"])
            if i is None:
                require(p["cycles"]==256 and p["data_rises"]==p["data_falls"]==0,"idle activity")
                continue
            require(p["cycles"]==period and p["register_edges"]>0 and p["output_edges"]>0,
                    "missing sequential activity")
            close(p["local_charging_nJ"]*1e6/MAC,p["local_charging_fJ_MAC"])
            q.append(p["output_edges"])
        output_edges.append(q)
        require(gate["cell_types"]=={"sg13g2_dfrbpq_1":2048} and gate["rows"]==16 and
                gate["bits_per_row"]==128 and gate["suppressed_edges"]==(period-1)*2048 and
                gate["clock_leaves"]>=gate["mixed_leaves"]>=gate["leaves_with_non_result_flops"]>0 and
                gate["exact_load_leaf_matches"]>0,"clock leaf audit")
        for condition,cap in (("nominal",2.76976),("max",3.16911)):
            close(gate[condition+"_pin_fF"],cap)
            close(gate[condition+"_saved_pin_nJ"],cap*1.44*gate["suppressed_edges"]/1e6)
    require(output_edges[0]==output_edges[1],"different output transaction activity")
    old,new=[r["designs"][k]["summary"] for k in DESIGNS]
    change=new["mean_local_nJ"]-old["mean_local_nJ"]
    require(change>0,"unexpected local charging comparison")
    close(r["delta"]["mean_local_nJ"],change)
    close(r["delta"]["percent"],change*100/old["mean_local_nJ"])
    close(r["delta"]["clock_contribution_percent"],(new["clock_nJ"]-old["clock_nJ"])*100/change)
    return True


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    mode=parser.add_mutually_exclusive_group()
    mode.add_argument("--check",action="store_true",help="offline evidence verification (default)")
    mode.add_argument("--run",action="store_true",help="rebuild reports and replay all PE windows")
    mode.add_argument("--reuse",action="store_true",help="read already generated local reports and counts")
    parser.add_argument("--openroad",type=Path,default=OR/"usr/bin/openroad")
    parser.add_argument("--out",type=Path,default=OUT)
    args=parser.parse_args()
    if args.run or args.reuse:
        import os
        os.environ.update(OPENBLAS_NUM_THREADS="1",OMP_NUM_THREADS="1")
        data=build(args.openroad.resolve(),args.reuse)
        verify_energy(data)
        args.out.write_text(json.dumps(data,indent=2,allow_nan=False)+"\n")
    else:
        verify_energy(json.loads(args.out.read_text()))
    print("PE power and settled charging evidence checked")


if __name__=="__main__":
    main()
