# 开发与复现实验

从工程根目录运行。当前完整离线检查使用 Python 3.11 及以上、NumPy、SciPy、GNU Make、Icarus Verilog 和 Yosys。首次参与请先看[入门指南](../community/README.md#中文)和 [v0.10 复核说明](spine_reproduce.md)。整模实验另需 PyTorch、safetensors、tokenizers 与 Transformers。首次验证环境为 Python 3.12、NumPy 2.5.4、PyTorch 2.14.1 CPU、safetensors 0.8.0、tokenizers 0.23.2、Transformers 5.19.0、Icarus Verilog 12.0 和 Yosys 0.33。

## 现有工作区

```bash
make check
make qwen
make logic
make replay-small
make replay-large
```

- check 在约数秒内运行软件回归、点积核、随机输入双槽仿真、结构检查和两套合成 SwiGLU 权重的切换演示。demo 会写入 build/demo。qwen 使用 build/samples 中的小切片。logic 只比较通用逻辑单元数。
- replay 直接读取 build 下已有的六位分包目录，再做一次完整的 CPU 前向，不需要联网或浮点原始权重。终端进度按层显示。8B 逐层解包，在这台 CPU 上约需几分钟。
- 工程内 build/eda 是在当前机器解压的临时开发工具。Makefile 优先选择这里的二进制，否则使用 PATH。没有全局安装。build 目录包含派生文件，不随轻量源码包发布。
- 第一批数据来自 [ModelScope 0.6B](https://modelscope.cn/models/Qwen/Qwen3-0.6B) 与 [ModelScope 8B](https://modelscope.cn/models/Qwen/Qwen3-8B)。分发模型前应核对对应许可与声明。源码包不含权重或分词表。

## 全新机器

按本机环境准备 iverilog、vvp、yosys 和 make。新建虚拟环境后安装依赖。只运行基础仿真时可改用 requirements.txt。

```bash
python3 -m venv .venv
source .venv/bin/activate
python3 -m pip install -r requirements-models.txt
make check
make fetch-small
make fetch-large
make samples
make qwen
make quality-small
make quality-large
python3 -m tools.models pack qwen3-06 --bits 6
python3 -m tools.models pack qwen3-8b --bits 6
make replay-small
make replay-large
```

只有 fetch 命令会联网。使用 curl 从官方仓库拉取约 1.5 GB、16.4 GB 的两套数据。预留原始文件、两套分包和临时输出空间，建议至少 30 GB 可用磁盘。校验值在 configs 中。若上游文件变化，下载器停止并要求人工审查新版本。已有检查点可通过 make 的 SMALL、LARGE 变量和打包工具的 --folder 选项指定。pack 拒绝覆盖已有目录，增量实验应指定新的 --out。

核验初始 GPU 假设与六位架构时使用以下命令。这里的销量只是敏感性场景。替换实际报价和实测吞吐后重新运行。

```bash
python3 explore.py --wbits 6 --bus 256 --fixed-w 13 --board-ex-mem 165 --nre-m 33 --units 100000
python3 explore.py --wbits 6 --bus 256 --fixed-w 13 --board-ex-mem 165 --nre-m 33 --units 600000
python3 split_memory.py --wbits 6 --weight-gbs 250
```

## 代码入口

| 功能 | 入口 |
|---|---|
| 权重写入与检查 | [image](../ick/image.py)、[quant](../ick/quant.py)、[w6](../ick/w6.py) |
| 主机槽位和演示 | [runtime](../ick/runtime.py)、[demo](../ick/demo.py) |
| 双槽与点积单元 | [ick_tile](../rtl/ick_tile.sv)、[w4a8_group](../rtl/w4a8_group.sv)、[w6_expand](../rtl/w6_expand.sv) |
| 实际切片仿真 | [仿真驱动](../tools/tile_sim.py)、[测试台](../tests/tile_tb.sv) |
| 模型准备与测量 | [下载及打包](../tools/models.py)、[质量评估](../tools/quality.py)、[分包回读](../tools/replay.py) |

当前不提供可编程逻辑器件的配置文件、芯片版图或生产烧录工具。CPU 回读使用浮点计算模拟量化。v0.4 单块投影内已完成浮点累加，整机仍需 DMA、注意力、调度与全局版本控制。

## v0.3 算子实验

工作区已有已校验的 Qwen3-8B 原始文件、W6 包、真实样本和单元库。下面的目标均不联网。轻量源码包保留 JSON 和 CSV 结果，不含模型、输入张量、EDA 二进制文件和单元库。

| 命令 | 输入与结果 |
|---|---|
| `make check` | 轻量软件单测和原有双槽回归。八种算子 RTL 需再运行下一项 |
| `make pe` | NumPy、Icarus Verilog，合成极值与随机回归，约数十秒 |
| `make pe-synth` | Yosys 通用逻辑，存储保持抽象 |
| `make pe-traffic` | 当前解码设置的访存推导 |
| `make pe-precision` | 校验原始 8B 模型并运行 1,728 个配对样本，更新精度结果 |
| `make pe-fixtures` | 从同一原始模型生成 build/pe/real.npz，核对锚点和最坏块。先准备精度结果 |
| `make pe-real` | 只读 real.npz，八种 RTL 真实输入回归 |
| `make pe-layout` | 另需 build/qwen3-8b-w6，离线重排首层 Q 与第 17 层 K 的两个权重片段，校验与真实样本逐码一致 |
| `make pe-map` | 需 yosys-abc 和指定标准单元库，输出映射面积、组合延迟和缓存实现对照 |
| `make pe-report` | 读取上述 RTL 与综合 JSON，核对结果、存储和周期，生成 results/pe_comparison.csv。单独执行时会使用已有结果 |

全新机器可以只跑前三项。真实数据需按上方操作执行 `make fetch-large`，运行 `make pe-precision pe-fixtures pe-real`。若有其他缓存目录，传入 `LARGE=/path/to/qwen3-8b` 即可。仅重排实验需先用 `python3 -m tools.models pack qwen3-8b --bits 6` 生成 W6 包。依赖任务请按顺序串行执行。

映射使用 OpenROAD [Nangate45 文件目录](https://github.com/The-OpenROAD-Project/OpenROAD-flow-scripts/tree/master/flow/platforms/nangate45/lib)中的 NangateOpenCellLibrary_typical.lib。参考[平台配置](https://github.com/The-OpenROAD-Project/OpenROAD-flow-scripts/blob/master/flow/platforms/nangate45/config.mk)选用同一驱动和负载口径。脚本会验证文件 SHA-256，若上游版本变更，请核对 [Git 对象](https://api.github.com/repos/The-OpenROAD-Project/OpenROAD-flow-scripts/git/blobs/90e4afb274cfc6514c587c434c77903d554117d1)。使用已有文件时指定 `make pe-map PE_LIB=/path/to/file.lib`。从项目根目录首次下载时可执行以下命令。

```bash
mkdir -p build/pe/deps
curl -fL --compressed --retry 2 -o build/pe/deps/typical.download \
  https://raw.githubusercontent.com/The-OpenROAD-Project/OpenROAD-flow-scripts/master/flow/platforms/nangate45/lib/NangateOpenCellLibrary_typical.lib
echo '8d540a4d4cf6d09d27c87ad067857a9c0c2eeb023ab7a56e058cd3113db4e9b1  build/pe/deps/typical.download' | sha256sum -c - && mv -n build/pe/deps/typical.download build/pe/deps/verified.lib
make pe-map
make pe-report
```

[仿真驱动](../tools/pe_bench.py)、[协议测试台](../tests/pe_tb.sv)、[Booth 穷举](../tests/booth_tb.sv)、[统一综合](../tools/pe_synth.py)和[汇总脚本](../tools/pe_report.py)可独立检查。综合日志和中间网表放在 build/pe/generic、mapped、registered。映射表不含 SRAM 宏，另列缓存展开为触发器的结果。测试使用 Yosys 0.33、配套 ABC 1.01 及 Icarus Verilog 12.0，其他版本的逻辑优化可能不同。

## v0.4 投影模块

仓库中的 [RTL](../rtl/ick_projection.sv)、[约束](../constraints/projection.sdc)、[形式化属性](../formal/projection_properties.sv)和 results 下的验证结果都随源码包提供。模型、提取张量、网表、单元库和二进制工具仅存在于开发工作区的 build 下。所有 projection 目标均离线运行。仿真会用系统临时目录，综合和时序会写入 build/projection。

### 现有工作区

```bash
make check
make -j4 projection-verify
```

完整验收重新执行单元测试、标量数值回归、故障与形式化检查、两套 RTL 仿真、标准单元映射、门级回归、静态时序、引脚开关活动统计和结果交叉核验。真实样本来自预先生成的 24 块张量。若需从原始模型重建，先单独运行 `make projection-fixtures`。配置机器内存较小时可去掉并行参数。

### 从源码包开始

只复核证据时，安装 requirements.txt 后执行 `make projection-report`。它核对现有 JSON、RTL、形式化属性、约束以及关键文件的摘要，更新预算和汇总。它不会重新运行仿真。修改代码后应重跑对应实验。报告之间的指纹用来发现误用历史结果，不能替代发行签名。

若希望无模型复现实际计算，安装 NumPy、Icarus Verilog、Yosys 和 GNU Make，再运行下列命令。

```bash
make test projection-fp projection projection-formal projection-faults
```

完整回归还需要下列依赖。

- 与 v0.3 相同的锁定版 Nangate45 typical 库、Yosys 0.33 和配套 ABC，单元库可通过 `PE_LIB` 指定。参考上方下载方法。
- 第二套仿真器 Verilator 5.020、GNU C++、GNU Make 和静态时序工具 [OpenSTA 2.0.17](https://packages.debian.org/bookworm/opensta)，命令名为 `sta`。本次使用 Ubuntu noble 的 verilator 5.020-1 与 Debian bookworm 的 opensta 0~20191111gitc018cb2+dfsg-1。使用其他版本时先检查工具语法、参考网表及约束覆盖。
- 已校验的真实样本 `PROJ_FIXTURE`，默认 build/projection/real.npz。生成样本时另需 requirements-models.txt、原始模型和 W6 包。独立工作区可传入原工作区的绝对路径。复用直接生成的离线样本时不需要加载整个模型。

在新机器已安装工具和单元库、尚无原模型及分包的情况下，可从项目根目录按下面的顺序准备。已有同名权重包时跳过 pack 操作。

```bash
python3 -m pip install -r requirements-models.txt
make fetch-large
python3 -m tools.models pack qwen3-8b --bits 6
make projection-fixtures
make -j4 projection-verify
```

### 单项排查

| 目标 | 输出与作用 |
|---|---|
| `projection-fp` | 穷举正有限 FP16 缩放编码，验证 FP32 加法器和乘法器 |
| `projection`、`projection-real` | Icarus 运行合成和真实输入，逐位核对每行并检查周期、反压 |
| `projection-cross` | Verilator 顶层 lint 及相同两套仿真。仅排除既有 PE-04 文件同时定义辅助模块的文件名告警 |
| `projection-faults`、`projection-formal` | 故障恢复测试及控制器安全性质证明 |
| `projection-map` | 重建完整标准单元网表，存储映射为触发器，生成 build/projection/mapped 下的 netlist.v 和 cells.v |
| `projection-gate`、`projection-sta`、`projection-activity` | 依赖 projection-map。门级仿真、4 ns 与 1 ns 预布局时序、两块真实输入与空闲对照。不同目标可在同一 make 命令里共用一次映射 |
| `projection-report` | 核对并生成 [工程汇总](../results/projection_summary.json)与[阵列预算](../results/projection_budget.json) |

用 `EDA_ROOT=/absolute/path/to/usr` 可切换本地解包的 EDA 工具。Makefile 默认选择工程内 build/eda/usr。没有本地工具时使用 PATH。单独运行 Python 脚本时也需提供可执行文件的搜索路径以及本地解包的 Icarus 所需的 IVL_DIR。控制器校验和计时均以首次同步复位之后为准。

### 本次复现环境

本机以 Linux x86-64 运行，系统软件包在工程内解包，未全局安装。独立目录使用相同版本、同一模型样本和同一库重跑。综合以相对路径读入 RTL，避免工程绝对路径进入 Yosys 生成的函数内部线名。本次两个目录的 netlist.v、cells.v 及映射 JSON 逐字节相同。其他工具链或不同工艺库需要重建和重新验证，不能沿用这些校验值。

| 依赖包 | 本次核对的 SHA-256 |
|---|---|
| [Verilator 5.020-1](https://mirrors.huaweicloud.com/repository/ubuntu/pool/universe/v/verilator/verilator_5.020-1_amd64.deb) | `bb74ca8c32c73eb903ee91da64c8b58cfbe095c229967a95782108afb67bb3ca` |
| [OpenSTA Debian amd64](https://packages.debian.org/bookworm/amd64/opensta/download) | `a7e48ea4fb0c3d96c3cf9f65514f6d5e557ebbd6f4a4b9017c6b511b117c7dbc` |

这两项是已验证环境的记录，源码包没有分发以上二进制文件。若使用已有系统工具，经版本和结果核对后即可复用。

## v0.5 驻留阵列

从[工程结论](array.md)开始。以下目标均离线执行，使用 v0.4 的工具和标准单元库。源码包保留可审核的结果，不包括模型、镜像、第三方库、构建和网表。所有命令从项目根目录运行。

| 目标 | 需要的输入和工作 |
|---|---|
| `make array-report` | Python 与 NumPy。复算调度，复核现有仿真、镜像、形式证明、结构和时序报告间的摘要与计数。没有重新运行模型和 EDA |
| `make check` | 软件、原双槽和点积仿真、基础综合。另有重排、阻塞、调度因果和电气修复测试 |
| `make array` | Verilator 与 C++，合成矩阵、尾波、阻塞、执行失败与恢复 |
| `make array-store array-formal array-multicast` | Icarus、Verilator、Yosys。两种槽实现、两套归纳证明、32 个接收端回读和预填充流量 |
| `make array-schedule array-decode` | NumPy。调度搜索及有限端口四路解码，见[两维阵列](array_schedule.md)和[跨阶段预取](decode_schedule.md) |
| `make array-fixtures` | 需已验证的原模型、W6 包和模型依赖。生成连续 32 词元的真实矩阵和摘要 |
| `make array-image` | 需 W6 包与上述样本。生成约 5.8 GB 流、逐字节回读并导出 1,805 轮调度。重新构建期间另需约 6 GB 空闲空间 |
| `make array-dispatch` | 从现有镜像重新核对摘要及真实样本，生成 build/array/decode/decode.jsonl |
| `make array-real array-cross` | 已生成的 real.npz。Verilator 两套实现与 Icarus 短轨迹 |
| `make array-buffer` | 依次执行 array-map、array-sta、缓冲插入、结构回读、再次 STA。使用下列抽象库 |
| `make array-gate` | 先执行 array-buffer，然后把真实短轨迹送入修复后的门级网表。无 SDF，SRAM 使用抽象行为模型 |
| `make -j3 array-verify` | 使用现有样本与镜像验收报告，重新运行单测、硬件、证明、时序、调度及摘要核验。无需重新生成 5.8 GB 流 |

新环境请先按上方 v0.4 步骤安装工具，设置 `PE_LIB` 或将锁定库放入 build/pe/deps/verified.lib。另从 [Nangate45 库目录](https://github.com/The-OpenROAD-Project/OpenROAD-flow-scripts/tree/master/flow/platforms/nangate45/lib)取得三份 FakeRAM Liberty 文件。已有离线副本可以通过 `ARRAY_LIB` 指定目录。脚本在映射前会按[锁定摘要](../tools/array_map.py)检查三份文件。校验不符时先核实上游版本。

```bash
mkdir -p build/array/lib
for shape in 1024x32 256x16 128x256
do
  file="fakeram45_${shape}.lib"
  curl -fL --compressed --retry 2 -o "build/array/lib/$file" \
    "https://raw.githubusercontent.com/The-OpenROAD-Project/OpenROAD-flow-scripts/master/flow/platforms/nangate45/lib/$file" || exit 1
done
```

完整重建时先准备 ModelScope 模型及 W6 包。已有原始模型和 W6 包可跳过前两条命令。变量 `LARGE`、`PROJ_PACK`、`ARRAY_FIXTURE` 可以指定本地路径。大文件和发行包分开存放，见[真实数据来源](array_fixtures.md)。

```bash
make fetch-large
python3 -m tools.models pack qwen3-8b --bits 6
make array-fixtures
make array-image
make -j3 array-verify
```

每次调度只描述一次推理步的静态事件和地址。未实现全局 DMA、分配器和硬件完成队列。发布程序应等待装载确认并隔离未提交的结果。不可直接把估算时刻作为忽略反压的发令许可。

## v0.6 跨簇共享激活

[工程决策](shared.md)与[验收摘要](../results/shared_summary.json)可直接阅读。源码包包含测试、工具与小型结果，不含模型、工艺库、网表及 EDA 二进制。只核对随包报告时，使用 Python 和 requirements.txt 安装的 NumPy 即可。

```bash
make shared-report
python3 -m unittest discover -s tests -p 'test_shared*.py' -v
```

`shared-report` 比对源码、数据和映射的摘要，重算轨道、周期、面积增量及能量分账，核验时序、错误处理和输出数量。它不会重新仿真或运行布局布线。更新上游 RTL、约束或脚本后要重建受影响的结果。

完整重建需先按 v0.4、v0.5 准备 Verilator、Icarus、Yosys、OpenSTA、标准单元及三种 FakeRAM Liberty。需要 v0.5 的 Qwen3-8B 六位分包、`array-fixtures`、`array-image` 和调度结果。库路径可用 PE_LIB 和 ARRAY_LIB 覆盖。ARRAY_FIXTURE、ARRAY_IMAGE、PROJ_PACK 分别对应上一版输入、重排后的镜像目录与 W6 包，SHARED_FIXTURE 指定新样本位置。请在项目根目录运行。

```bash
make shared-fixtures
make -j3 shared-verify
```

八簇的完整时序和 RTL 编译需要较大内存。可去掉 `-j3` 依次执行。各目标按下表拆分。

| Make 目标 | 检查内容 |
|---|---|
| shared-private、shared-direct、shared、shared-widths | 八个私有样本，八簇直连，八簇寄存，两簇和四簇寄存 |
| shared-cross、shared-admission、shared-formal | 四态短例、锁竞争与错误隔离、流控归纳及完整波次 |
| shared-route、shared-corridor、shared-sta | 抽象轨道分配，25% 预留下的加高方案，接收寄存器代表位时序 |
| shared-map、shared-control、shared-direct-sta、shared-fabric | 层次化映射，局部修复，独立计算路径分段 RC，整组分段线容筛查 |
| shared-power、shared-relay、shared-energy | 端口活动，中继寄存器能量，网络增量与收支平衡 |
| shared-schedule、shared-report | 有限端口调度与独立证据复核 |

完整网表在 `build/shared/fabric/fixed.v`。带电源轨预留的 X4 走线清单在 `build/shared/physical/guarded/group8_BUF_X4_528.csv`。这些是布局前结果。用真实库替换前须重新做宏端口、引脚尺寸、能量单位和条件检查。

下例仅演示每个 1,024 位码字读取 25 pJ，其他能量项为零时的敏感性。四项读写参数的单位均为每个完整逻辑字的 pJ。最后一项是单份激活存储常驻功率 mW。若宏表按 32 位给能量，先合计同时工作的 32 个码宏，剔除已计输出负载和重复静态项。正的 activation_saving_nJ 表示在指定口径下共享更省。

```bash
python3 -m tools.shared_budget --read-code-pj 25 --read-scale-pj 0 \
  --write-code-pj 0 --write-scale-pj 0 --background-mw 0
python3 -m tools.shared_budget --read-code-pj 25 --read-scale-pj 0 \
  --write-code-pj 0 --write-scale-pj 0 --background-mw 0 \
  --direct-active 4 --held-cycles 1024 --double-rc --layer 17
```

`--direct-active` 单独比较 X4 未做分支门控的直连网和相同数量的活跃私有簇。两个方案经历相同的静止等待时间。私有侧保留八份存储背景功耗，仅活动簇有读写及本地总线翻转。未计空闲计算逻辑的额外活动、等待期间控制树和时钟树的耗电，也未加入真实芯片的供电损耗。

## v0.7 单波激活与物理实现

源码包内有小型结果、脚本、约束及测试。按项目根目录运行。快速核对只需 Python 3.12 和 NumPy，读取已有证据，不调用模型、综合器或布局工具。

```bash
make edge-report
python3 -m unittest discover -s tests -p 'test_edge*.py' -v
```

硬件重建沿用 v0.5 和 v0.6 的模型包、`array-fixtures`、`shared-fixtures`、标准单元库、三份 FakeRAM Liberty、工具和结果。先重建旧版基线或保留源码包中的对应 JSON。以下新增文件均取自 [OpenROAD-flow-scripts 的 Nangate45 平台](https://github.com/The-OpenROAD-Project/OpenROAD-flow-scripts/tree/master/flow/platforms/nangate45)。程序会核对本次使用的文件摘要，有差异时需要单独重新建立基准。

| 本地路径 | 平台内文件 |
|---|---|
| `build/physical07/download/` | `lef/NangateOpenCellLibrary.tech.lef`、`lef/NangateOpenCellLibrary.macro.mod.lef`、`rcx_patterns.rules` |
| `build/shared/physical/` | `lef/fakeram45_128x256.lef`、`make_tracks.tcl`、`setRC.tcl` |

本轮使用 [OpenROAD v2.0-17598-ga008522d8](https://github.com/Precision-Innovations/OpenROAD/releases/tag/2024-12-14)，亦可参考[构建说明](https://openroad.readthedocs.io/en/latest/user/Build.html)。`OPENROAD` 指向可执行程序。两个输入目录可由 `EDGE_TECH`、`EDGE_MACROS` 改写。工程内的安装方式只对 `build/physical07/local/` 下的程序设置局部共享库搜索路径。

```bash
make edge edge-cross edge-narrow edge-bypass edge-decode edge-gate edge-source
make edge-control edge-schedule
make edge-rc-energy
make edge-store edge-layout edge-pad-energy
make edge-report
```

以上为分项调试入口，共同依赖在多条命令之间可能重新运行。一次性重建可用 `make edge-verify`，内存充裕时可加 `-j2`。完整布局、门级回放及穷举门控仿真耗时较长。首次下载只运行快速核对即可检查交付结果。

- `edge-control` 在完整八簇映射上检查门控与估算负载。`edge-road` 和 `edge-rc-energy` 在 16 位切片上实际导入 DEF、提取寄生并用输入轨迹重算切换成本。
- `edge-baseline` 重建故意保留的未闭合基线，只跑到全局路由。仅此分支允许记录工具触发的 RSZ-0060，报告要求保留失败数据。其余路径的报错会中止验收。
- `edge-padded`、`edge-trim` 分别重建入口延迟补偿版和缩窄版。后者由 `tools.edge_store.floorplan` 生成布局脚本，保持外部时序预算。每版由第二个 OpenROAD 进程重新读入实际写出的 DEF 和 SPEF。检查电源连通后，Verilator 对读回的网表执行零延迟重放。Icarus 四态回归覆盖原始映射和门控功能，布线后仿真未反标 SDF。
- `edge-pad-energy` 核对补偿版输入链的插入前后口径。重建 SPEF 的操作会更新文件头日期，因而原始文件摘要会变。重建后需同步生成下游证据，不能混用两次运行的产物。
- 附加物理包按 `ick/build/` 分目录。将其与源码解压到同一父目录后，可以用 `python3 -m tools.edge_annotation padded` 和 `python3 -m tools.edge_annotation trim` 核对网名和无负载例外。物理包不含发行受限的工艺库、EDA 程序、训练数据或权重。


`results/edge_layout.html` 可直接离线打开。在默认 LEF 目录和两份详细布局存在时，用 `python3 -m tools.edge_layout` 更新。只更新页面不需要重复运行布局工具。修改默认库路径时请为布局查看器保留上述两份宏 LEF 的默认目录。

用 `make edge-release` 重新打包源码和物理结果。两包解压到同一父目录后，在解出的 `ick/` 下运行 `python3 -m tools.edge_release --verify`，核对源码、路由文件摘要、寄生网覆盖和零违规记录。基线的 OpenDB 内含工艺库信息，未打入物理包。重跑它需按上面说明准备工艺输入。

## v0.8 真实存储宏与八簇物理实现

[验收范围和未解决问题](silicon.md)覆盖八簇内核与独立试块。发布包不含厂方 PDK、OpenROAD、模型权重或能够直接流片的 GDS。

### 离线复核

从两个压缩包所在目录执行以下命令，建议使用空的输出目录。两个包共享顶层目录 ick。只核对源码与归档数值时可省略物理包与 silicon-artifacts。

```bash
sha256sum -c ICK-01-Silicon-v0.8.zip.sha256
sha256sum -c ICK-01-Routing-v0.8.zip.sha256
unzip -q ICK-01-Silicon-v0.8.zip -d review
unzip -q ICK-01-Routing-v0.8.zip -d review
cd review/ick
make silicon-report
make silicon-artifacts
```

离线复核依赖 Python 和 NumPy。silicon-artifacts 重新读取原始日志、DEF 与版图视图，重算三档时序、各层拥塞、物理引脚连接关系，核对独立存储试块散列及清单。silicon-report 成功表示证据内部一致，production_qualified 应为 false。make check 另需通用 RTL 工具，见本页开头。

### 从锁定输入重建

沿用 v0.6 的 build/shared/real.npz 与 v0.7 的基线数据。若需重新生成样本，按上述 v0.6 步骤准备同版本权重、激活和镜像。此版使用 Yosys 0.33、Icarus Verilog 12、Verilator、OpenROAD 2.0-17598-ga008522d8 和 SciPy 稀疏求解器。仿真工具实际版本见 [silicon_rtl.json](../results/silicon_rtl.json)。本机的 OpenROAD 位于 build/physical07/local/usr/bin/openroad，也可设置 OPENROAD 指向已配置运行库的可执行文件。PDK 输入由 [sg13g2.json](../configs/sg13g2.json) 的 68 项散列约束，三份平台脚本来自 [OpenROAD 流程的 IHP 平台目录](https://github.com/The-OpenROAD-Project/OpenROAD-flow-scripts/tree/master/flow/platforms/ihp-sg13g2)。若平台上游变化使散列不符，使用同散列缓存。下载仅在显式执行 silicon-fetch 时触发。

```bash
make silicon-fetch
make silicon-pdk
make silicon-verify
```

完整流程会重新综合、布局并更新相应结果，建议在单独工作树串行执行。静态 IR 计算需要 SciPy。silicon-verify 包含两版初排和分区版额外一次消拥塞，第一版 12 轮试验及投影块详细布线属于额外实验。v0.7 的九宏双轨敏感性使用归档数据验证，有原先 PDK 与详细布线文件时才需执行 make silicon-power 重算旧对照。

| 目标 | 作用 |
|---|---|
| make silicon-rtl | 100 个厂方功能模型、宏实例和端口清单、四态和完整作业回放 |
| make silicon-bank / make silicon-wbank | 独立激活和权重试块的综合、详细布线、寄生、时序及功能检查 |
| make silicon-flow | 技术映射、投影块全局布线、分区 LEF、两版顶层布局、时钟树、布线引导、供电连通性及三档时序 |
| make silicon-delta | 按需读取、容量枚举、Liberty 条件能量及两种激活存储的匹配综合 |
| make silicon-layout / make silicon-grid | 由两套物理结果生成交互布局和供电模型 |
| make silicon-refine | 仅重跑分区端口版的一轮消拥塞和时序，需要已有 placed.odb |
| make silicon-release | 核对当前完整证据，创建源码与物理包、文件清单和整包 SHA-256 |

中间状态位于 build/silicon 下。pe 存放单个投影分区。fabric 存放第一版布局和时钟树，initial 存放它的初始全局布线。local 是分区端口版，refined 从 local/placed.odb 做单轮消拥塞。bank/10 和 bank/15 是激活试块，wbank/base 和 wbank/fixed 是权重试块。独立供电与时序计算均保留名义 RC 的限制。

分步重跑可用 `python3 -m tools.silicon_flow --help` 查看阶段名。额外试验可在同版布局数据库上执行 `python3 -m tools.silicon_flow --stage route` 和 `make silicon-detail`。前者读取第一版布局并请求 12 轮迭代，后者重新开始投影块的详细布线，完成后再提取 SPEF 和跑三档时序。两项均需大量时间与内存，本版没有将中止时的中间状态计为通过。压缩包不携带含工艺库内容的 ODB，重跑这些步骤要先恢复 PDK 并生成布局数据库。


## v0.9 八簇本地控制与流水

[工程报告](pipe.md)记录正常与失败实验。[热图](../results/pipe_congestion.html)无需联网。下载的源码包可独立执行 `make pipe-report` 与 `python3 -m unittest discover -s tests -p 'test_pipe*.py'`。将物理证据包解压到同一父目录后，用 `make pipe-artifacts` 重新解析 DEF、GRT、STA、时钟树和引脚连接证据，并复核文件散列。离线复核不会重新运行 EDA 工具。

物理重建沿用 v0.8 的固定版本 PDK、OpenROAD、Yosys、Icarus 和 Verilator。需按前述步骤准备真实投影及共享样本。两代源码都保留了模块名 `ick_projection`，仿真只编译 `tools.pipe_bench.FILES` 给出的清单。编译时勿同时加入旧版 `rtl/ick_projection.sv`。物理综合通过 `tools.pipe_map.FILES` 分成三层，簇和顶层对子模块使用黑盒，随后读取相应角的时序模型及真实引脚抽象。

| 命令 | 输入与产物 |
|---|---|
| `make silicon-pdk` | 校验本地工艺文件锁 |
| `make pipe-weight pipe-bench pipe-reduce pipe-lean` | 宏、整组回放、归约形式证明和简化保持逻辑试验 |
| `make pipe-flow` | 三级综合、布局、CTS、分层全局布线、供电网连通、三角 STA，更新 pipe_flow.json |
| `make pipe-relay` | 用当前放置网表中的两条发令树重放缓冲器移动试验 |
| `make pipe-energy pipe-bus pipe-congestion` | 额外依赖 v0.8 原始本地构建的 PE、local 和 refined 数据库，复算门级活动、广播电容和拥塞 |
| `make pipe-verify` | 依次重建上述结果和运行测试 |
| `make pipe-detail` | 独立、耗时的单 PE 详细布线和寄生检查，完成后才可用 `python3 -m tools.pipe_flow extracted` 将新结果纳入物理报告，需重建依赖报告 |
| `make pipe-release` | 校验并生成两个 v0.9 压缩包和 SHA-256 文件 |

分步调试用 `python3 -m tools.pipe_flow pe`、`lane`、`fabric`，依次执行。fabric 步骤先引用 6 轮的簇布局模型，随后将簇复布至 32 轮，再按新模型计时。重复运行 fabric 前重新执行 lane 以恢复原始模型。部分工具按固定版综合网表的单元名和散列检查，可复现性依赖工具版本和确定的输入样本。更换工具后需重新核对锚点、基线和全部物理结果。

源码与证据包均不分发厂方 PDK、OpenDB 数据库、真实模型参数、外部工具或可流片 GDS。证据包含边界 LEF、时序抽象、DEF、连线导引、日志及局部电容数据。
