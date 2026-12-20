# ICK-01

**A reloadable inference accelerator, starting with the projection operator.**

[简体中文](README.zh-CN.md) · [Run the RTL](community/README.md) · [Design notes](docs/pipe.md) · [Results](results/pipe_summary.json) · [Licensing](LICENSING.md)

How much work can a chip do with a weight tile before fetching it again? ICK-01 explores that question with an eight-cluster SystemVerilog array, a host-side model format and a set of reproducible experiments. Each cluster keeps two weight tiles in writable SRAM, reuses one across up to eight token positions and can preload the next. Activations are stored once and broadcast to selected clusters.

**Research status · v0.9** — The isolated projection block passes three global-route timing estimates. The eight-cluster top still fails routing and timing. There is no fabricated silicon, measured system power or demonstrated cost or energy advantage over a GPU.

## v0.10 · Eight-cluster routing and low-load broadcast

The [split-bus experiment](docs/spine.md) separates command capture from slot reservation and gates the two physical halves of the array. The lower-buffer variant reproduced all 8,096 FP32 outputs at one extra cycle per wave. Estimated distribution energy for one cluster and one token fell from 761.88 to 345.72 nJ. Full occupancy cost rose 2.7% and routing overflow increased from 10,748 to 105,753. The original topology remains the physical baseline. On that topology alone, increasing the routing budget from five to nine iterations reduced overflow to 9,962. Timing still fails at all three corners.

[New RTL](rtl/ick_spine_array.sv) · [Six-run congestion map](results/spine_grid.html) · [Evidence](results/spine.json) · [Reproduction](docs/spine_reproduce.md) · [Replica selection](ick/spine.py)

Run `make spine-report` to verify the stored results and offline visualization. The diagram and tables below describe the v0.9 reference.

![Eight clusters share an A8 activation store. Each has two W6 slots and two projection engines with FP32 output.](docs/assets/ick-architecture.svg)

## Run the first experiment

From the repository root on Ubuntu 24.04 with Python 3 and Icarus Verilog installed, run

```sh
python3 community/smoke.py
```

The test compares the [actual four-lane FP32 reduction RTL](rtl/ick_pipe_reduce.sv) to an independent integer reference over 17,331 cycles. The final line should say `PASS  21 resets and 845 expected fp_error pulses matched.` The test deliberately exercises non-finite results. It needs no model, GPU, PDK or Python packages.

| What to try next | What it tells you |
| --- | --- |
| [Installation and test guide](community/README.md) | Hand-check an input, run `make check` and read the expected skip. |
| [Host demo](ick/demo.py) · `make demo` | Load synthetic model A, switch to B, then roll back to A and compare results. |
| [Offline summary](results/pipe_summary.json) · `make pipe-report` | Check source fingerprints and recorded results without rerunning place and route. |
| [Physical experiments](docs/development.md#v09-八簇本地控制与流水) | Rebuild with separately obtained tools and process data. `make pipe-artifacts` requires additional local evidence. |

## What the array does

The [array](rtl/ick_pipe_array.sv) processes signed 6-bit weights and 8-bit activations in groups of 128. Each of 16 engines computes integer dot products, applies two scales, and accumulates FP32 in a fixed order. A command reserves output space. Selected clusters drain independently under backpressure and commit as a group. A failed or reset command has no committed output.

Only working tiles reside in volatile SRAM. A host can change model data without changing the silicon. A full model still needs external storage and data movement. This array implements projections. End-to-end attention, serving and a production memory system remain open work.

## What has been demonstrated

| v0.9 evidence | Result | Boundary |
| --- | --- | --- |
| [Eight-cluster RTL](docs/pipe_bench.md) | 8,096 FP32 values matched bit for bit across 18 commands | One unstalled wave took 4,142 cycles. This is a kernel latency. |
| [IHP SG13G2 study](docs/pipe.md) | 100 single-port SRAM macros, 840 KiB physical capacity | Hierarchical layout with an 82.127 mm² top outline. |
| [Timing at 10 ns](docs/pipe.md) | Slow corner setup / hold of +0.715 / +0.129 ns for one engine and −18.000 / −6.982 ns for the top | Global routing estimates. Top-level overflow is 10,753 units. |
| [Distribution](results/pipe_bus.json) and [local switching](docs/pipe_energy.md) | Estimated distribution energy fell 30.4% at full occupancy but rose 98.9% for one token on one cluster versus v0.8 | Local engine charging also rose 32.9%. These estimates cover different components. |

To inspect the [congestion map](results/pipe_congestion.html), open the downloaded HTML locally. The [Chinese engineering log](HISTORY.zh-CN.md) preserves earlier designs and assumptions. Current gaps include detailed routing, extracted timing, power integrity, DRC/LVS, independent reproduction and silicon measurements. See the [candidate notes](community/RELEASE.md) for scope.

## Help test a hypothesis

Try reducing activation-macro pin congestion while holding the top outline fixed, or gate unused broadcast branches and report the one-token **and** full-occupancy costs. A reproducible counterexample is welcome. This project began as an AI-assisted study by a non-specialist. Independent engineering review is especially valuable.

[Contributing](CONTRIBUTING.md) · [Security reporting](SECURITY.md) · [Third-party inputs](THIRD_PARTY.md)

## Use and licensing

Hardware and designated design generators use **CERN-OHL-S-2.0**, standalone software **Apache-2.0**, and documentation and results **CC BY 4.0**. Companies may use the design commercially under the applicable public licenses. Where the reciprocal obligations conflict with a planned delivery, [separate paid terms](COMMERCIAL.md) may be negotiated for rights the project controls. See the [license notice](LICENSE), [path assignments](REUSE.toml) and [hardware guide](LICENSING.md). The [contributor agreement](CLA.md) addresses alternative licensing of accepted contributions.
