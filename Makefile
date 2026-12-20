PYTHON ?= python3
export PYTHONDONTWRITEBYTECODE := 1
export OPENBLAS_NUM_THREADS := 1
EDA_ROOT ?= $(CURDIR)/build/eda/usr
ifneq ($(wildcard $(EDA_ROOT)/bin/iverilog),)
export PATH := $(EDA_ROOT)/bin:$(PATH)
export IVL_DIR := $(EDA_ROOT)/lib/x86_64-linux-gnu/ivl
endif

.PHONY: check test rtl synth demo qwen
check: test rtl synth demo
test:
	$(PYTHON) -m unittest discover -s tests -v
rtl:
	$(PYTHON) tests/rtl_test.py
	$(PYTHON) -m tools.tile_sim
	$(PYTHON) -m tools.tile_sim --w6
synth:
	mkdir -p build
	yosys -q -l build/synth.log -p 'read_verilog -sv rtl/w4a8_group.sv rtl/ick_tile.sv; hierarchy -check -top ick_tile; proc; opt; memory -nomap; opt; check -assert; select -assert-count 64 t:$$mul; select -assert-count 1 t:$$mem_v2; stat; write_json build/tile.json'
	yosys -q -l build/expand.log -p 'read_verilog -sv rtl/w6_expand.sv; hierarchy -check -top w6_expand; proc; opt; check -assert; stat'
demo:
	$(PYTHON) -m ick.demo
qwen:
	$(PYTHON) -m tools.tile_sim --samples build/samples
	$(PYTHON) -m tools.tile_sim --samples build/samples --w6

SMALL ?= build/models/qwen3-06
LARGE ?= build/models/qwen3-8b
.PHONY: fetch-small fetch-large samples quality-small quality-large replay-small replay-large
fetch-small:
	$(PYTHON) -m tools.models fetch qwen3-06 --folder "$(SMALL)"
fetch-large:
	$(PYTHON) -m tools.models fetch qwen3-8b --folder "$(LARGE)"
samples:
	$(PYTHON) -m tools.models samples qwen3-06 --folder "$(SMALL)"
	$(PYTHON) -m tools.models samples qwen3-8b --folder "$(LARGE)"
quality-small:
	$(PYTHON) -m tools.quality "$(SMALL)" --validate
quality-large:
	$(PYTHON) -m tools.quality "$(LARGE)" --model qwen3-8b --modes w4 w4a8kv8 w6 w6a8g128kv8 w6a8g32kv8 w8a8g128kv8
replay-small:
	$(PYTHON) -m tools.replay build/qwen3-06-w6 --compare results/quality06.json
replay-large:
	$(PYTHON) -m tools.replay build/qwen3-8b-w6 --compare results/quality8.json

.PHONY: logic
logic:
	$(PYTHON) -m tools.logic

# Operator study. No downloads are performed by these targets.
PE_LIB ?= build/pe/deps/verified.lib
PE_FIXTURE ?= build/pe/real.npz
.PHONY: pe pe-real pe-fixtures pe-layout pe-synth pe-map pe-traffic pe-precision pe-report
pe:
	$(PYTHON) -m tools.pe_bench
pe-real:
	$(PYTHON) -m tools.pe_bench --real "$(PE_FIXTURE)"
pe-fixtures:
	$(PYTHON) -m tools.pe_fixtures "$(LARGE)" --out "$(PE_FIXTURE)"
pe-layout:
	mkdir -p build/pe
	$(PYTHON) -m tools.pe_layout --real "$(PE_FIXTURE)" >build/pe/layout.json
	cp build/pe/layout.json results/pe_layout.json
pe-precision:
	mkdir -p build/pe
	$(PYTHON) -m tools.pe_precision "$(LARGE)" >build/pe/precision.json
	cp build/pe/precision.json results/pe_precision.json
pe-synth:
	$(PYTHON) -m tools.pe_synth
pe-map:
	$(PYTHON) -m tools.pe_synth --lib "$(PE_LIB)"
pe-traffic:
	$(PYTHON) -m tools.pe_traffic --output results/pe_traffic.json
pe-report:
	$(PYTHON) -m tools.pe_report

# v0.4. Generate fixtures once before the model-dependent targets.
PROJ_FIXTURE ?= build/projection/real.npz
PROJ_PACK ?= build/qwen3-8b-w6
.PHONY: projection projection-fp projection-formal projection-faults projection-fixtures \
        projection-real projection-cross projection-map projection-gate projection-sta \
        projection-activity projection-report projection-verify
projection:
	$(PYTHON) -m tools.projection
projection-fp:
	$(PYTHON) -m tools.check_dot_scale
	$(PYTHON) -m tools.check_fadd
	$(PYTHON) -m tools.check_fmul --output results/fmul.json
projection-formal:
	$(PYTHON) -m tools.projection_formal
projection-faults:
	$(PYTHON) -m tools.projection_faults
projection-fixtures:
	$(PYTHON) -m tools.projection_fixtures "$(LARGE)" --packed "$(PROJ_PACK)" --out "$(PROJ_FIXTURE)"
projection-real:
	$(PYTHON) -m tools.projection --real "$(PROJ_FIXTURE)"
projection-cross:
	$(PYTHON) -m tools.projection --sim verilator
	$(PYTHON) -m tools.projection --sim verilator --real "$(PROJ_FIXTURE)"
projection-map:
	$(PYTHON) -m tools.projection_synth --lib "$(PE_LIB)"
projection-gate: projection-map
	$(PYTHON) -m tools.projection --sim gate
	$(PYTHON) -m tools.projection --sim gate --real "$(PROJ_FIXTURE)"
projection-sta: projection-map
	$(PYTHON) -m tools.projection_sta --lib "$(PE_LIB)"
projection-activity: projection-map
	$(PYTHON) -m tools.projection_activity --real "$(PROJ_FIXTURE)" --lib "$(PE_LIB)"
projection-report:
	$(PYTHON) -m tools.projection_budget
	$(PYTHON) -m tools.projection_report
projection-verify: test projection-fp projection projection-real projection-cross projection-faults projection-formal projection-gate projection-sta projection-activity
	$(MAKE) projection-report

# v0.5. Generate the real fixture separately, then use array-verify offline.
ARRAY_FIXTURE ?= build/array/real.npz
ARRAY_LIB ?= build/array/lib
.PHONY: array array-fixtures array-real array-cross array-store array-formal array-schedule \
        array-multicast array-decode array-layout array-map array-sta array-buffer array-gate array-report array-verify
array:
	$(PYTHON) -m tools.array_bench
array-fixtures:
	$(PYTHON) -m tools.array_fixtures "$(LARGE)" --packed "$(PROJ_PACK)" --out "$(ARRAY_FIXTURE)" --report results/array_fixtures.json
array-real:
	$(PYTHON) -m tools.array_bench --real "$(ARRAY_FIXTURE)"
array-cross:
	$(PYTHON) -m tools.array_bench --real "$(ARRAY_FIXTURE)" --macro
	$(PYTHON) -m tools.array_bench --sim iverilog --short --real "$(ARRAY_FIXTURE)"
array-store:
	$(PYTHON) -m tools.weight_store
array-formal:
	$(PYTHON) -m tools.weight_formal
	$(PYTHON) -m tools.multicast_formal
array-schedule:
	$(PYTHON) -m tools.array_schedule
array-multicast:
	$(PYTHON) -m tools.array_multicast
array-decode:
	$(PYTHON) -m tools.decode_schedule
array-map:
	$(PYTHON) -m tools.array_map --lib "$(PE_LIB)" --memdir "$(ARRAY_LIB)"
array-sta: array-map
	$(PYTHON) -m tools.array_sta --lib "$(PE_LIB)" --memdir "$(ARRAY_LIB)"
array-buffer: array-sta
	$(PYTHON) -m tools.array_buffer --lib "$(PE_LIB)" --memdir "$(ARRAY_LIB)"
array-gate: array-buffer
	$(PYTHON) -m tools.array_bench --real "$(ARRAY_FIXTURE)" --sim gate --short --macro --lib "$(PE_LIB)"
array-report:
	$(PYTHON) -m tools.array_report
array-verify: test array-gate array array-real array-cross array-store array-formal array-schedule array-multicast array-decode
	$(MAKE) array-report
array-layout:
	$(PYTHON) -m tools.array_layout --packed "$(PROJ_PACK)"
.PHONY: array-dispatch array-image
array-dispatch:
	$(PYTHON) -m tools.array_dispatch --real "$(ARRAY_FIXTURE)"
array-image: array-layout
	$(MAKE) array-dispatch

# v0.6. Same eight tiles for the private baseline and broadcast clusters.
SHARED_FIXTURE ?= build/shared/real.npz
ARRAY_IMAGE ?= build/array/decode
.PHONY: shared-fixtures shared shared-private shared-direct shared-widths shared-cross \
        shared-formal shared-map shared-route shared-corridor shared-sta shared-power shared-relay \
        shared-energy shared-control shared-direct-sta shared-fabric shared-schedule shared-report shared-verify
shared-fixtures:
	$(PYTHON) -m tools.shared_fixtures --real "$(ARRAY_FIXTURE)" --packed "$(PROJ_PACK)" --directory "$(ARRAY_IMAGE)" --out "$(SHARED_FIXTURE)"
shared:
	$(PYTHON) -m tools.shared_bench --real "$(SHARED_FIXTURE)"
shared-private:
	$(PYTHON) -m tools.shared_bench --real "$(SHARED_FIXTURE)" -n 1 --private --relay 0
shared-direct:
	$(PYTHON) -m tools.shared_bench --real "$(SHARED_FIXTURE)" --relay 0
shared-widths:
	$(PYTHON) -m tools.shared_bench --real "$(SHARED_FIXTURE)" -n 2
	$(PYTHON) -m tools.shared_bench --real "$(SHARED_FIXTURE)" -n 4
shared-cross:
	$(PYTHON) -m tools.shared_bench --real "$(SHARED_FIXTURE)" -n 2 --short --inferred
	$(PYTHON) -m tools.shared_bench --real "$(SHARED_FIXTURE)" -n 8 --short --inferred
shared-formal:
	$(PYTHON) -m tools.shared_formal
shared-map:
	$(PYTHON) -m tools.shared_map --lib "$(PE_LIB)" --memdir "$(ARRAY_LIB)"
shared-route:
	$(PYTHON) -m tools.shared_route --export build/shared/physical/routes
shared-sta: shared-route
	$(PYTHON) -m tools.shared_route_sta --lib "$(PE_LIB)" --memdir "$(ARRAY_LIB)"
shared-power:
	$(PYTHON) -m tools.shared_power --lib "$(PE_LIB)" --memdir "$(ARRAY_LIB)" --real "$(ARRAY_FIXTURE)"
shared-relay: shared-map shared-power
	$(PYTHON) -m tools.shared_relay --lib "$(PE_LIB)"
shared-energy: shared-relay shared-sta
	$(PYTHON) -m tools.shared_energy --lib "$(PE_LIB)"
shared-control: shared-map
	$(PYTHON) -m tools.shared_control --lib "$(PE_LIB)" --memdir "$(ARRAY_LIB)"
shared-direct-sta: shared-map shared-route
	$(PYTHON) -m tools.shared_direct_sta --lib "$(PE_LIB)" --memdir "$(ARRAY_LIB)"
shared-fabric: shared-control shared-route
	$(PYTHON) -m tools.shared_fabric --lib "$(PE_LIB)" --memdir "$(ARRAY_LIB)"
shared-schedule:
	$(PYTHON) -m tools.shared_schedule
shared-report:
	$(PYTHON) -m tools.shared_report
shared-verify: shared-map shared-cross shared-admission test shared shared-private shared-direct shared-widths \
               shared-formal shared-energy shared-corridor shared-fabric shared-direct-sta shared-schedule
	$(MAKE) shared-report
shared-corridor:
	$(PYTHON) -m tools.shared_corridor
.PHONY: shared-admission
shared-admission:
	$(PYTHON) -m tools.shared_admission

# v0.7. Reuse v0.6 locked projections and A samples. Keep physical jobs
# explicit since their EDA tools and LEFs are not part of the source archive.
EDGE_TECH ?= build/physical07/download
EDGE_MACROS ?= build/shared/physical
OPENROAD ?= $(if $(shell command -v openroad),$(shell command -v openroad),$(CURDIR)/build/physical07/local/usr/bin/openroad)
.PHONY: edge edge-cross edge-narrow edge-bypass edge-gate edge-decode edge-map edge-control \
        edge-energy edge-compact edge-schedule edge-geometry edge-road edge-store \
        edge-rc-energy edge-report edge-verify
edge:
	$(PYTHON) -m tools.edge_bench --real "$(SHARED_FIXTURE)" --mode wide
edge-cross:
	$(PYTHON) -m tools.edge_bench --real "$(SHARED_FIXTURE)" --mode cross
edge-narrow:
	$(PYTHON) -m tools.edge_bench --real "$(SHARED_FIXTURE)" --mode narrow
edge-bypass:
	$(PYTHON) -m tools.edge_bench --real "$(SHARED_FIXTURE)" --mode bypass
edge-gate:
	$(PYTHON) -m tools.edge_gate
edge-decode: edge
	$(PYTHON) -m tools.edge_decode --real "$(SHARED_FIXTURE)"
edge-map:
	$(PYTHON) -m tools.edge_map --lib "$(PE_LIB)" --memdir "$(ARRAY_LIB)"
edge-control: edge-map
	$(PYTHON) -m tools.edge_control --lib "$(PE_LIB)" --memdir "$(ARRAY_LIB)"
edge-compact:
	$(PYTHON) -m tools.compact_store --lib "$(PE_LIB)" --memdir "$(ARRAY_LIB)"
edge-energy:
	$(PYTHON) -m tools.isolation_energy --lib "$(PE_LIB)" --memdir "$(ARRAY_LIB)" --real "$(ARRAY_FIXTURE)"
edge-schedule:
	$(PYTHON) -m tools.edge_schedule
edge-geometry:
	$(PYTHON) -m tools.physical07 --lib "$(PE_LIB)" --techdir "$(EDGE_TECH)"
edge-road: edge-geometry
	$(PYTHON) -m tools.physical07_road --lib "$(PE_LIB)" --techdir "$(EDGE_TECH)" --openroad "$(OPENROAD)"
edge-rc-energy: edge-road edge-energy edge
	$(PYTHON) -m tools.edge_rc_energy --lib "$(PE_LIB)" --memdir "$(ARRAY_LIB)" --real "$(ARRAY_FIXTURE)"
EDGE_PR = $(PYTHON) -m tools.edge_store --lib "$(PE_LIB)" --memdir "$(ARRAY_LIB)" --techdir "$(EDGE_TECH)" --macrodir "$(EDGE_MACROS)" --openroad "$(OPENROAD)"
EDGE_PWR = --lib "$(PE_LIB)" --memdir "$(ARRAY_LIB)" --real "$(ARRAY_FIXTURE)"
.PHONY: edge-source edge-baseline edge-padded edge-trim edge-pad-energy
edge-source:
	$(PYTHON) -m tools.edge_source
edge-baseline: edge-compact
	$(EDGE_PR) --global-only
	$(EDGE_PR) --check global
edge-padded: edge-compact
	$(EDGE_PR) --padded
	$(EDGE_PR) --padded --check detailed
	$(PYTHON) -m tools.edge_annotation padded
edge-trim: edge-compact
	$(EDGE_PR) --trim
	$(EDGE_PR) --trim --check detailed
	$(PYTHON) -m tools.edge_annotation trim
edge-pad-energy: edge-padded edge-trim edge-rc-energy
	$(PYTHON) -m tools.edge_padding_energy $(EDGE_PWR)
	$(PYTHON) -m tools.edge_pad_rc $(EDGE_PWR)
edge-store: edge-baseline edge-padded edge-trim
edge-report:
	$(PYTHON) -m tools.edge_report
edge-verify: edge-layout edge-source edge-gate edge-decode edge-cross edge-bypass edge-narrow edge-control edge-schedule edge-pad-energy edge-store
	$(MAKE) test edge-report

.PHONY: edge-layout edge-release
edge-layout: edge-padded edge-trim
	$(PYTHON) -m tools.edge_layout
edge-release: edge-report
	$(PYTHON) -m tools.edge_release

# v0.8. SG13G2 full SRAM group. Source-only audits need neither a PDK nor OpenROAD.
SILICON_FLOW = $(PYTHON) -m tools.silicon_flow --openroad "$(OPENROAD)"
.PHONY: silicon-fetch silicon-pdk silicon-capacity silicon-rtl silicon-selective silicon-map \
        silicon-flow silicon-bank silicon-wbank silicon-energy silicon-delta silicon-grid silicon-power \
        silicon-layout silicon-report silicon-verify silicon-release silicon-artifacts \
        silicon-refine silicon-detail
silicon-fetch:
	$(PYTHON) -m tools.silicon_pdk --fetch
silicon-pdk:
	$(PYTHON) -m tools.silicon_pdk
silicon-capacity: silicon-pdk
	$(PYTHON) -m tools.silicon_capacity
silicon-rtl: silicon-pdk
	$(PYTHON) -m tools.silicon_rtl --real "$(SHARED_FIXTURE)"
silicon-selective: silicon-rtl
	$(PYTHON) -m tools.silicon_selective --real "$(SHARED_FIXTURE)"
silicon-map: silicon-pdk
	$(PYTHON) -m tools.silicon_map
silicon-flow: silicon-map
	$(SILICON_FLOW) --stage all
	$(SILICON_FLOW)
silicon-refine:
	$(SILICON_FLOW) --stage refined
	$(SILICON_FLOW) --stage refined_sta
	$(SILICON_FLOW) --stage paths.refined.typ
	$(SILICON_FLOW) --stage paths.refined.slow
	$(SILICON_FLOW) --stage paths.refined.fast
	$(SILICON_FLOW)
silicon-detail:
	$(SILICON_FLOW) --stage detail
	$(SILICON_FLOW) --stage extracted
	$(SILICON_FLOW) --detail
silicon-bank: silicon-pdk
	$(PYTHON) -m tools.silicon_bank --run --openroad "$(OPENROAD)"
silicon-wbank: silicon-pdk
	$(PYTHON) -m tools.silicon_wbank --run --openroad "$(OPENROAD)"
silicon-energy: silicon-capacity
	$(PYTHON) -m tools.silicon_energy
silicon-delta: silicon-selective silicon-energy
	$(PYTHON) -m tools.silicon_delta
silicon-grid:
	$(PYTHON) -m tools.silicon_grid
	$(PYTHON) -m tools.silicon_grid --local
	$(PYTHON) -m tools.silicon_grid_ir
	$(PYTHON) -m tools.silicon_grid_ir --local
silicon-power:
	$(PYTHON) -m tools.silicon_power $(EDGE_PWR) --openroad "$(OPENROAD)"
silicon-layout:
	$(PYTHON) -m tools.silicon_layout
silicon-report:
	$(PYTHON) -m tools.silicon_report
silicon-artifacts:
	$(PYTHON) -m tools.silicon_release --verify
silicon-release: silicon-report
	$(PYTHON) -m tools.silicon_release
silicon-verify:
	$(MAKE) silicon-flow
	$(MAKE) silicon-delta
	$(MAKE) silicon-bank
	$(MAKE) silicon-wbank
	$(MAKE) silicon-layout
	$(MAKE) silicon-grid
	$(MAKE) silicon-report
	$(MAKE) test

# v0.9 registered command, SRAM response and FP32 paths
PIPE_FLOW = $(PYTHON) -m tools.pipe_flow --openroad "$(OPENROAD)"
.PHONY: pipe-map pipe-bench pipe-reduce pipe-weight pipe-lean pipe-flow pipe-detail \
        pipe-energy pipe-bus pipe-relay pipe-congestion pipe-report pipe-verify pipe-release pipe-artifacts
pipe-bench: silicon-pdk
	$(PYTHON) -m tools.pipe_bench
pipe-reduce: silicon-pdk
	$(PYTHON) -m tools.pipe_reduce --run
pipe-weight: silicon-pdk
	$(PYTHON) -m tools.pipe_weight
pipe-lean: silicon-pdk
	$(PYTHON) -m tools.pipe_lean
pipe-map: silicon-pdk
	$(PYTHON) -m tools.pipe_map
pipe-flow: pipe-map
	$(PIPE_FLOW) all
	$(PIPE_FLOW) report
pipe-detail:
	$(PIPE_FLOW) detail
pipe-bus:
	$(PYTHON) -m tools.pipe_bus --openroad "$(OPENROAD)"
pipe-relay:
	$(PYTHON) -m tools.pipe_relay --openroad "$(OPENROAD)"
pipe-energy:
	$(PYTHON) -m tools.pipe_energy --run --openroad "$(OPENROAD)"
pipe-congestion:
	$(PYTHON) -m tools.pipe_congestion --openroad "$(OPENROAD)"
pipe-report:
	$(PYTHON) -m tools.pipe_report
pipe-verify:
	$(MAKE) pipe-weight pipe-bench pipe-reduce pipe-lean
	$(MAKE) pipe-flow
	$(MAKE) pipe-bus pipe-energy pipe-congestion pipe-relay
	$(MAKE) test pipe-report
pipe-release: pipe-report
	$(PYTHON) -m tools.pipe_release
pipe-artifacts:
	$(PYTHON) -m tools.pipe_release --verify

# v0.10 eight-cluster top study. Reuse frozen v0.9 child placements.
.PHONY: spine-bench spine-flow spine-collect spine-report spine-artifacts
spine-bench: silicon-pdk
	$(PYTHON) -m tools.spine_bench
spine-flow:
	OPENROAD="$(OPENROAD)" $(PYTHON) -m tools.spine_flow all
spine-collect:
	$(PYTHON) -m tools.spine_report --collect
	$(PYTHON) -m tools.spine_grid --collect --openroad "$(OPENROAD)"
spine-report:
	$(PYTHON) -m tools.spine_report
	$(PYTHON) -m tools.spine_grid
spine-artifacts:
	$(PYTHON) -m tools.spine_report --artifacts
	$(PYTHON) -m tools.spine_grid --artifacts
