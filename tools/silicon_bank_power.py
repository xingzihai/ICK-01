"""Independent VCD/Liberty checks and DC-load audit for the SG13G2 bank."""
import csv
import re
from collections import Counter

CYCLES = 256
NS = 6.0
VDD = 1.2
PJ_PER_W = NS * 1000
PROFILES = ("idle", "read", "write")


def required(condition, message):
    if not condition:
        raise ValueError(message)


def normalize_vcd(path, dest):
    """Icarus timestamps include the warmup before $dumpvars. Keep exactly 256 clocks."""
    data = path.read_text()
    first = int(re.search(r"^#(\d+)", data, re.M)[1])
    data = re.sub(r"^#(\d+)", lambda m: "#" + str(int(m[1]) - first), data, flags=re.M)
    dest.write_text(re.sub(r"\$date.*?\$end", "$date unspecified $end", data, flags=re.S))


def waveform(vcd, profile):
    """Decode direct Icarus vector changes, including scalar aliases."""
    widths = dict(A_CLK=1, A_WEN=1, A_REN=1, A_MEN=1, A_ADDR=8, A_DIN=64,
                  A_DOUT=64, A_BM=64, rdata=64)
    scopes = []
    variables = {}
    last = {}
    changes = {k: Counter() for k in widths}
    stamp = -1
    required(re.search(r"\$timescale\s+1ps\s+\$end", vcd), "expected 1ps VCD")
    for line in vcd.splitlines():
        if line.startswith("$scope "):
            scopes.append(line.split()[2])
        elif line.startswith("$upscope"):
            scopes.pop()
        elif line.startswith("$var "):
            _, _, width, key, name = line.split()[:5]
            expected = ["silicon_bank_tb", "dut"] + ([] if name == "rdata" else ["u_ram"])
            if scopes == expected and name in widths:
                required(int(width) == widths[name], f"VCD width {name}")
                variables[key] = name
        elif line.startswith("#"):
            stamp = int(line[1:])
        elif line and line[0] in "b01zx":
            value, key = line[1:].split() if line[0] == "b" else (line[0], line[1:])
            if key not in variables:
                continue
            name = variables[key]
            required(set(value) <= set("01"), f"unknown {name} at {stamp}")
            new = int(value, 2)
            if name not in last:
                required(stamp == 0, "missing initial state")
            delta = last.get(name, new) ^ new
            while delta:
                bit = (delta & -delta).bit_length() - 1
                changes[name][(bit, (new >> bit) & 1)] += 1
                delta &= delta - 1
            last[name] = new
    required(last.keys() == widths.keys() and stamp == CYCLES * NS * 1000, "incomplete window")
    required(changes["A_CLK"] == {(0, 1): CYCLES, (0, 0): CYCLES}, "clock count")
    for key, fixed in dict(A_WEN=profile == "write", A_REN=profile == "read",
                           A_MEN=profile != "idle", A_BM=2**64 - 1).items():
        required(not changes[key] and last[key] == fixed, f"unexpected {key}")
    for key, expected in dict(A_DIN=profile == "write", A_DOUT=profile == "read",
                              rdata=profile == "read", A_ADDR=profile != "idle").items():
        required(bool(changes[key]) == expected, f"activity missing or spurious on {key}")
    return changes


def liberty_events(liberty, profile):
    # Only address/data inputs and active clock change in these steady-state windows.
    def scalar(pin, condition, edge):
        section = liberty.split("pin(" + pin + ")", 1)[1].split("pin(", 1)[0]
        for block in section.split("internal_power()")[1:]:
            cond = re.search(r'when\s*:\s*"([^"]+)"', block)
            if cond and re.sub(r"\s+", "", cond[1]) == condition:
                return float(re.search(edge + r'_power\("scalar"\)\s*\{\s*values\s*\(([.\d]+)\)', block)[1])
        raise ValueError(f"missing {pin} internal_power, condition {condition}")
    mode = dict(read="A_MEN&!A_WEN&A_REN", write="A_MEN&A_WEN&!A_REN",
                idle="!A_MEN&!A_WEN&!A_REN")[profile]
    control = "!A_MEN" if profile == "idle" else "A_MEN"
    return (scalar("A_CLK", mode, "rise"),
            {pin: [scalar(f"{pin}[{msb}:0]", control, edge) for edge in ("fall", "rise")]
             for pin, msb in (("A_DIN", 63), ("A_ADDR", 7))})


def prepare_loads(d, profile, caps, sram_lib, logic_lib, tech):
    vcd = d / f"{profile}.vcd"
    normalize_vcd(d / "activity.vcd", vcd)
    changes = waveform(vcd.read_text(), profile)
    clk, table = liberty_events(sram_lib, profile)
    inputs = sum(table[key][edge] * n for key in table for (_, edge), n in changes[key].items()) / CYCLES
    # Read outputs are a black-box propagation boundary in this OpenSTA build.
    # Count 0->1 events times (SPEF wire + load pin) * V^2 on both sides of the FF.
    ff = logic_lib.split("cell (sg13g2_dfrbpq_1)", 1)[1].split("pin (D)", 1)[1]
    dcap = float(re.search(r"\bcapacitance\s*:\s*([.\d]+)", ff)[1])
    def charge(net, idx, key, load):
        return changes[key][idx, 1] * (caps[f"{net}[{idx}]"] + load) * VDD**2 / CYCLES

    read_out = sum(charge("ram_data", i, "A_DOUT", dcap) for i in range(64))
    outputs = re.findall(r"sg13g2_dfrbpq_1 (\w+)\s*\([^;]*?\.D\(ram_data\[(\d+)\]\),\s*"
                         r"\.Q\(rdata\[\2\]\)", (d / "routed.v").read_text())
    required(sorted(int(i) for _, i in outputs) == list(range(64)), "output pipeline changed")
    extra = {name: charge("rdata", int(i), "rdata", 0.006) for name, i in outputs}
    with (d / f"{profile}.loads.tcl").open("w") as f:
        for layer in ["Metal1", "Via1", "Metal2", "Via2", "Metal3", "Via3", "Metal4", "Via4", "Metal5"]:
            block = tech.split("\nLAYER " + layer + "\n", 1)[1].split("END " + layer, 1)[0]
            resistance = float(re.search(r"^\s*RESISTANCE\s+(?:RPERSQ\s+)?([.\d]+)", block, re.M)[1])
            print(f"[[ord::get_db_tech] findLayer {layer}] setResistance {resistance}", file=f)
        print(f"set macro_dynamic {(clk+inputs+read_out)/PJ_PER_W:.14g}", file=f)
        for name, energy in extra.items():
            print(f"set extra({name}) {energy/PJ_PER_W:.14g}", file=f)

    # Specify four small perimeter taps per supply. Audit the snapped SPICE nodes below.
    for rail, voltage in (("VDD", VDD), ("VSS", 0.0)):
        part = (d / "routed.def").read_text().split("SPECIALNETS 2 ;")[1].split("END SPECIALNETS")[0]
        part = part.split(f"    - {rail} ")[1].split(" ;", 1)[0]
        rings = re.findall(r"Metal4 0 \+ SHAPE RING \( (\d+) (\d+) \)", part)
        required(len(rings) == 4, f"{rail} ring corners")
        (d / f"{rail}.src").write_text("".join(f"{int(x)/1000},{int(y)/1000},1.44,{voltage}\n" for x,y in rings))
    return dict(transitions={k: sum(c.values()) for k, c in changes.items()}, sram_clk_pJ=clk,
                sram_inputs_pJ=round(inputs, 7), sram_output_wire_and_d_pJ=round(read_out, 7),
                ff_output_wire_and_port_pJ=round(sum(extra.values()), 7)), set(extra)


def measure_dc(d, profile, rail, power_w, macro_w):
    spice = (d / f"{profile}.{rail}.sp").read_text()
    taps = re.findall(r"^V\d+ Node_Metal5_(\d+)_(\d+) 0 DC (\S+)", spice, re.M)
    required(len(taps) == 4 and all(float(v) == (VDD if rail == "VDD" else 0) for _,_,v in taps),
             "expected four Metal5 voltage sources")
    currents = {node:float(i) for node,i in re.findall(r"^I\d+ (\S+) 0 DC (\S+)", spice, re.M)}
    with (d / f"{profile}.{rail}.csv").open() as f:
        rows = list(csv.DictReader(f))
    pins = {r["Terminal"]:r for r in rows if r["Instance"] == "u_ram"}
    required(set(pins) == ({"VDD!", "VDDARRAY!"} if rail == "VDD" else {"VSS!"}), "SRAM power pins")
    macro_ma = {}
    terminals = {}
    for pin, r in pins.items():
        x,y = [round(float(r[col])*1000) for col in ("X location", "Y location")]
        node = f'ITermNode_{r["Layer"]}_{x}_{y}'
        required(re.search(rf"^R\d+ {node} Node_Metal4_.* R=1\.000000e-03", spice, re.M), "no M4 contact")
        terminals[pin] = node
        macro_ma[pin] = round(currents[node] * 1000, 7)
    supply = sum(currents.values())
    required(abs(supply * VDD / power_w - 1) < 0.001, f"{rail} load mismatch")
    required(abs(sum(macro_ma.values()) * 0.001 * VDD / macro_w - 1) < 0.002, "macro load mismatch")
    voltage = VDD if rail == "VDD" else 0.0
    worst = max(abs(float(r["Voltage"]) - voltage) for r in rows)
    return dict(source_xy_um=sorted([[int(x)/1000, int(y)/1000] for x,y,_ in taps]),
                current_mA=round(supply*1000, 6), macro_mA=macro_ma, worst_terminal_mV=round(worst*1000, 5),
                solver=grid_sensitivity(spice, rows, rail, currents, terminals))


def summarize_power(d, profile, events, output_cells):
    rows = [line.split() for line in (d / f"{profile}.power").read_text().splitlines()]
    raw = float(next(row[4] for row in rows if row and row[0] == "Total"))
    clock = float(next(row[4] for row in rows if row and row[0] == "Clock"))
    cells = {row[4]:list(map(float,row[:4])) for row in (line.split() for line in
             (d / f"{profile}.instances").read_text().splitlines()[3:]) if row}
    required(abs(sum(cell[3] for cell in cells.values())/raw - 1) < 0.0001, "power instance sum")
    required(all(cells[name][1] == 0 for name in output_cells | {"u_ram"}),
             "OpenSTA output activity changed, avoid double-counting")
    macro = cells["u_ram"]
    dyn = sum(events[k] for k in ("sram_clk_pJ", "sram_inputs_pJ", "sram_output_wire_and_d_pJ"))
    macro_w = dyn / PJ_PER_W + macro[2]
    power = raw - macro[3] + macro_w + events["ff_output_wire_and_port_pJ"] / PJ_PER_W
    log = (d / f"{profile}.log").read_text()
    dc = {rail: measure_dc(d, profile, rail, power, macro_w) for rail in ("VDD","VSS")}
    worst = list(map(float,re.findall(r"Worstcase IR drop:\s*([.e+\d-]+)", log)))
    required(len(worst) == 2, "missing rail analysis")
    for key, drop in zip(("VDD","VSS"),worst):
        dc[key]["worst_grid_mV"] = round(drop * 1000, 5)
    return dict(**events, annotated_pins=int(re.search(r"Annotated (\d+) pin activities", log)[1]),
                opensta_raw_pJ=round(raw*PJ_PER_W, 6), opensta_clock_group_pJ=round(clock*PJ_PER_W, 6),
                opensta_macro_raw_internal_pJ=round(macro[0]*PJ_PER_W, 6),
                macro_leakage_nW=round(macro[2]*1e9, 5), adjusted_estimate_pJ=round(power*PJ_PER_W, 6),
                adjusted_mW=round(power*1000, 6), dc=dc)


def grid_sensitivity(spice, rows, rail, currents, terminals):
    """Check KCL and remove OpenROAD's artificial 1mΩ bridges between macro stripes."""
    import numpy as np
    from .silicon_power import solve

    ids = {}
    def node(key):
        return ids.setdefault(key,len(ids))

    resistors = re.findall(r"^R\d+ (\S+) (\S+) R=(\S+)", spice, re.M)
    a = np.array([node(x) for x,_,_ in resistors])
    b = np.array([node(y) for _,y,_ in resistors])
    r = np.array([float(value) for _,_,value in resistors])
    sources = np.array([ids[s] for s in re.findall(r"^V\d+ (\S+)",spice,re.M)])
    load = np.zeros(len(ids))
    for k,amps in currents.items():
        load[ids[k]] = amps
    drops, _, feed, residual, loss = solve(len(ids),a,b,r,sources,load[:,None])
    errors = []
    for row in rows:
        x,y = [round(float(row[col])*1000) for col in ("X location","Y location")]
        key = f'ITermNode_{row["Layer"]}_{x}_{y}'
        observed = abs(float(row["Voltage"]) - (VDD if rail == "VDD" else 0))
        errors.append(abs(drops[ids[key],0] - observed))
    required(max(errors) < 5e-6, f"{rail} independent DC disagreement {max(errors)}")

    # Replace only the virtual SRAM ports. The M4 rails and all extracted vias remain.
    keep = np.ones(len(ids), dtype=bool)
    shares = [0.2,0.5,0.8] if rail=="VDD" else [1.0]
    matrix = np.repeat(load[:,None],len(shares),axis=1)
    macro = sum(load[ids[k]] for k in terminals.values())
    for pin,label in terminals.items():
        index = ids[label]
        keep[index] = False
        touch = (a==index)|(b==index)
        adjacent = np.where(a[touch]==index,b[touch],a[touch])
        n = 64 if pin=="VDDARRAY!" else 68
        required(len(set(adjacent))==len(adjacent)==n and np.all(r[touch]==0.001), "macro contact model")
        weights = 1-np.array(shares) if pin=="VDDARRAY!" else np.array(shares)
        matrix[adjacent,:] += macro*weights/n
    edges = keep[a]&keep[b]
    remap = np.cumsum(keep)-1
    adj = matrix[keep]
    required(np.allclose(adj.sum(axis=0),load.sum()), "redistribution changed total current")
    separate,_,_,res2,loss2 = solve(len(adj),remap[a[edges]],remap[b[edges]],r[edges],
                                   remap[sources],adj)
    # Four ideal vertical feeds at existing M5 stripes over the two SRAM power regions.
    # Their upstream metal and source impedance are outside this block.
    targets = [float(v["Y location"])*1000 for v in rows if v["Instance"]=="u_ram"]
    if rail=="VSS":
        targets = [targets[0]-35000,targets[0]+25000]
    points = [(int(k.split("_")[2]),int(k.split("_")[3]),v) for k,v in ids.items()
              if k.startswith("Node_Metal5_")]
    anchors = []
    for ty in sorted(targets):
        for tx in (202560,607680):
            x,y,idx = min(points,key=lambda t:(t[0]-tx)**2+(t[1]-ty)**2)
            required(abs(x-tx)<3000 and abs(y-ty)<16000, "missing stripe tap")
            anchors.append((x,y,idx))
    expanded = np.r_[sources,[idx for _,_,idx in anchors]]
    eight,_,_,res3,loss3 = solve(len(adj),remap[a[edges]],remap[b[edges]],r[edges],
                                 remap[expanded],adj)
    # Equal tap count, all on the ring, isolates the effect of source location.
    perimeter = []
    ring_y = sorted(set(int(y) for y in re.findall(r"^V\d+ Node_Metal5_\d+_(\d+)",spice,re.M)))
    for y in ring_y:
        for tx in (270000,540000):
            perimeter.append(min((p for p in points if p[1]==y), key=lambda p: abs(p[0]-tx)))
    edge_sources = np.r_[sources,[idx for _,_,idx in perimeter]]
    edge,_,_,res4,_ = solve(len(adj),remap[a[edges]],remap[b[edges]],r[edges],
                             remap[edge_sources],adj)
    return dict(extra_ring_taps_xy_um=[[x/1000,y/1000] for x,y,_ in perimeter],
                extra_taps_xy_um=[[x/1000,y/1000] for x,y,_ in anchors],
                terminal_max_error_uV=round(max(errors)*1e6,5),
                max_kcl_error_A=float(max(residual.max(),res2.max(),res3.max(),res4.max())),
                raw_spice_loss_uW=round(float(loss[0])*1e6,6),
                source_mA=[round(float(i)*1e3,7) for i in feed[:,0]],
                separated_stripes=[dict(non_array_share=s if rail=="VDD" else None,
                    worst_mV=round(float(separate[:,j].max())*1e3,5),
                    loss_uW=round(float(loss2[j])*1e6,6),
                    eight_ring_taps_worst_mV=round(float(edge[:,j].max())*1e3,5),
                    eight_taps_worst_mV=round(float(eight[:,j].max())*1e3,5),
                    eight_taps_loss_uW=round(float(loss3[j])*1e6,6)) for j,s in enumerate(shares)])
