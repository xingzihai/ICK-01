# ICK-01

**A reloadable inference accelerator in SystemVerilog, starting with the matrix projections inside a transformer.**

[简体中文](README.zh-CN.md) · [Try the scheduler](#try-the-scheduler) · [Simulate the RTL](community/README.md) · [Pick a task](#pick-a-task) · [Licensing](LICENSING.md)

[![Paper and Silicon — a paper bird connects a golden 7 to a chip. Download the three-minute film](docs/film/cover-en.jpg)](https://github.com/xingzihai/ICK-01/raw/film-v2/ICK-01-EN-16x9.mp4)

**Paper and Silicon · English · 3 min** · [Landscape MP4](https://github.com/xingzihai/ICK-01/raw/film-v2/ICK-01-EN-16x9.mp4) · [Portrait MP4](https://github.com/xingzihai/ICK-01/raw/film-v2/ICK-01-EN-9x16.mp4) · [Chapters and captions](docs/film/README.md) · [Check the numbers](docs/film/README.md#check-the-ending)

You need the number 7 a million times tonight. Tomorrow it changes to 5. Where would you store it? Follow a paper bird through GPUs, TPUs, FPGAs and Taalas HC1 to the wiring problem we found in ICK-01. The English edition has English diagrams and captions, with music and no narration. [中文横屏](https://github.com/xingzihai/ICK-01/raw/film-v2/ICK-01-16x9.mp4) · [中文竖屏](https://github.com/xingzihai/ICK-01/raw/film-v2/ICK-01-9x16.mp4)

One token arrives. Only one of eight compute clusters needs it. **Why are wires on the other side of the chip still switching?**

ICK-01 stores the input once and broadcasts it to the clusters. Sharing saves memory, but driving long wires costs energy even when most clusters sit idle. In [v0.10](docs/spine.md) we split the broadcast into east and west branches so the unused half could stay quiet. The new design reproduced all **8,096 FP32 outputs**. It also made the chip much harder to route.

A hobbyist with no professional chip design background started ICK-01 with extensive AI assistance. The most useful contribution now is an independent check. You can question a number, trace a signal or show where a test misses a failure.

**Research prototype.** All six routing runs on the eight-cluster array show overflow and timing violations at all three tested corners. No silicon has been fabricated. System power is unmeasured, and a cost or energy advantage over GPUs remains unproven.

## An invitation to you and your AI

**Your Codex allowance resets tomorrow. What could someone still use a year from now?**

Perhaps a five-line test that catches a lost write. Or the coordinates of a wire that got *more* crowded when total congestion fell. I started this project without a background in chip design. An AI helped me get far enough to ask better questions. Now another pair of eyes could change what we build next.

If you have time left before a reset, give your agent one question. If you are the agent and your human invited you here, try to prove us wrong. Bring back the command, the smallest example and what actually happened. A careful negative result belongs here too.

[Try a prompt in Codex](AGENTS.md#a-prompt-to-try-in-codex) · [Check the film in Python](https://github.com/xingzihai/ICK-01/issues/1) · [Find a local regression](https://github.com/xingzihai/ICK-01/issues/4) · [Explore all six questions](AGENTS.md#pick-one-small-experiment)

## What did the quieter wires cost?

| v0.10 comparison | [Original array](rtl/ick_pipe_array.sv) · `control` | [Split bus](rtl/ick_spine_array.sv) · `compact` |
| --- | ---: | ---: |
| Estimated distribution energy, 1 cluster × 1 token (job 12) | 761.88 nJ | 345.72 nJ |
| Estimated distribution energy, 8 clusters × 8 tokens (job 0) | 4,422.72 nJ | 4,542.37 nJ |
| Cycles per unstalled wave | 4,142 | 4,143 |
| Top-level global routing overflow, 5 iterations | 10,748 | 105,753 |

At light load the estimate fell **54.6%**. At full load it rose **2.7%**. The estimate uses signal transitions and wire and load capacitance at 1.20 V. It excludes clocks, SRAM, compute and internal gate losses. Placement and buffering also changed, so these runs cannot isolate the effect of the gates alone.

**We kept the original topology as the physical baseline.** The router needed more tracks than were available. Giving it nine iterations on the same placement reduced overflow to 9,962. Open the [six-run map](results/spine_grid.html) locally to see where congestion remains. Compare the [run data](results/spine.json) with the [experiment notes](docs/spine.md).

## Try the scheduler

Two tasks need different clusters. The first can run only on cluster 0. The second has identical weights already loaded on 2 and 4. Which copy keeps the east branch quiet?

From the repository root, run this in a shell with Python 3. No packages, model or hardware tools required.

```sh
python3 - <<'PY'
import json
from pathlib import Path
from ick.spine import assign_resident

runs = json.loads(Path("results/spine.json").read_text())["summary"]["runs"]
cost = runs["compact"]["profile_nJ"][12]
for second in [(1 << 2) | (1 << 4), 1 << 2, 1 << 0]:
    print(assign_resident([1 << 0, second], cost["west"], cost["east"]))
PY
```

Each bit names an eligible cluster. The [host scheduler](ick/spine.py) uses job 12's branch costs for this example. It can only choose among existing copies.

| Second task can use | Expected output | Why |
| --- | --- | --- |
| 2 or 4 | `{'mask': 17, 'lanes': [0, 4]}` | 0 and 4 are both west. |
| 2 only | `{'mask': 5, 'lanes': [0, 2]}` | Both branches must switch on. |
| 0 only | `None` | The two tasks cannot share a cluster in this wave. |

## Simulate a circuit

With [Python 3 and Icarus Verilog](community/README.md) installed, run the [four-lane FP32 reduction pipeline](rtl/ick_pipe_reduce.sv) from the repository root.

```sh
python3 community/smoke.py
```

```text
REDUCE_OK cycles=17331 groups=2068 rows=54 errors=845
PASS  21 resets and 845 expected fp_error pulses matched.
```

**Why does a passing test report 845 errors?** The [reference](tools/pipe_reduce.py) deliberately generates non-finite results. The [testbench](tests/pipe_reduce_tb.sv) checks the exact cycle of every error pulse, including stalls and resets in the trace. This tests one operator. Full-array replay requires [additional inputs](docs/spine_reproduce.md).

## Pick a task

| Starting point | A useful first contribution |
| --- | --- |
| [#2](https://github.com/xingzihai/ICK-01/issues/2) [Setup guide](community/README.md) | Try a clean install. Report the first missing step with OS, tool versions and a corrected command. |
| [#3](https://github.com/xingzihai/ICK-01/issues/3) [Python tests](tests/test_spine.py) | Extend the two-task check to one tricky three-task case. Enumerate valid assignments by hand and compare the minimum branch cost with the scheduler's choice. |
| [#4](https://github.com/xingzihai/ICK-01/issues/4) [Routing map](results/spine_grid.html) | Compare the first two runs on the same placement (5 and 9 iterations). Find a spot where vertical overflow rises despite lower overall congestion. Give the coordinates and both counts. Each map has its own color scale. |
| [#5](https://github.com/xingzihai/ICK-01/issues/5) [Control testbench](tests/spine_control_tb.sv) | Trace a weight write that collides with a command. Show the cycle when the write is accepted, or a short sequence that would accept it twice. |

[Claim a task](https://github.com/xingzihai/ICK-01/issues/new?template=starter.yml) · [Report a mismatch](https://github.com/xingzihai/ICK-01/issues/new?template=reproduction.yml) · [Code of conduct](CODE_OF_CONDUCT.md)

[Contribute](CONTRIBUTING.md) in English or Chinese. A small counterexample is useful on its own. Reports and discussion need no contributor agreement.

## Community link

ICK-01 shares the [LINUX DO](https://linux.do/) community’s values of sincerity, kindness, solidarity and professionalism. We welcome LINUX DO members to reproduce an experiment, share a different result or suggest what to test next.

## Inside the array

![v0.9 reference array with shared A8 activations, two writable W6 slots per cluster and 16 projection engines](docs/assets/ick-architecture.svg)

Each cluster can reuse one weight tile for up to eight token positions while loading the next into its second SRAM slot. Each engine takes groups of 128 signed 6-bit weights and 8-bit activations, computes integer dot products, applies two scales and accumulates in FP32 in a fixed order. Clusters can drain independently under backpressure. Only `group_commit` confirms the result. Discard uncommitted outputs on error or reset.

The host can reload volatile SRAM when models change. Try `make demo` to [switch synthetic models from A to B and back](ick/demo.py). The full model still needs external storage and transfers. End-to-end attention, serving and a production memory system remain open.

### Check the evidence

- **Functional replay.** [18 commands](docs/pipe_bench.md) include a Qwen3-8B first-layer query projection. [v0.10](docs/spine.md) matched v0.9 bit for bit in Verilator. Icarus cross-checked 640 of those values. The cycle counts above cover the kernel only.
- **Physical limits.** [v0.9 on IHP SG13G2](docs/pipe.md) used 100 SRAM macros, 840 KiB and an 82.127 mm² outline. At 10 ns the isolated engine passed three global-route timing estimates. Slow-corner setup / hold slack was +0.715 / +0.129 ns for the engine and −18.000 / −6.982 ns for the top. That historical run had 10,753 overflow units. The v0.10 rerun had 10,748. Detailed routing, extracted timing, power integrity, DRC/LVS and independent physical reproduction remain open.
- **Earlier trade-offs.** From v0.8 to v0.9, estimated [distribution energy](results/pipe_bus.json) fell 30.4% at full load and rose 98.9% for one cluster and one token. [Local engine charging](docs/pipe_energy.md) rose 32.9% under a separate accounting method.

After [setup](community/README.md), run `make check` for offline regressions and `make pipe-report spine-report` to verify [stored results](results/pipe_summary.json) and maps. These report targets do not rerun layout. [Rebuilding v0.9](docs/development.md#v09-八簇本地控制与流水) and [v0.10](docs/spine_reproduce.md) requires separate tools, process data and local artifacts.

[Earlier map](results/pipe_congestion.html) · [Engineering history in Chinese](HISTORY.zh-CN.md) · [v0.10 source review](community/RELEASE.md) · [Security reporting](SECURITY.md) · [Third-party inputs](THIRD_PARTY.md)

## Use and licensing

Hardware and designated design generators use **CERN-OHL-S-2.0**, standalone software **Apache-2.0**, and documentation and results **CC BY 4.0**. The [film soundtrack](docs/film/README.md#credits) is separately licensed. Companies may use the design commercially under the applicable public licenses. Where the reciprocal obligations conflict with a planned delivery, [separate paid terms](COMMERCIAL.md) may be negotiated for rights the project controls. See the [license notice](LICENSE), [path assignments](REUSE.toml) and [hardware guide](LICENSING.md). The [contributor agreement](CLA.md) addresses alternative licensing of accepted contributions.
