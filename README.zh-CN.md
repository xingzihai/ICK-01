# ICK-01

**用 SystemVerilog 研究一颗能更换模型的推理芯片，从 Transformer 里的矩阵投影做起。**

[English](README.md) · [试试调度器](#试试调度器) · [仿真电路](community/README.md#中文) · [认领小任务](#认领小任务) · [许可说明](LICENSING.md)

[![纸与硅 · 一个 7，五种 AI 芯片。点击下载三分钟横屏影片](docs/film/cover.jpg)](https://github.com/xingzihai/ICK-01/raw/film-v2/ICK-01-16x9.mp4)

**《纸与硅》 · 3 分钟**　[横屏 MP4](https://github.com/xingzihai/ICK-01/raw/film-v2/ICK-01-16x9.mp4) · [竖屏 MP4](https://github.com/xingzihai/ICK-01/raw/film-v2/ICK-01-9x16.mp4) · [字幕与分章讲解](docs/film/README.md) · [复算片尾数据](docs/film/README.md#check-the-ending)

今晚要用一百万次的 7，明早得换成 5。你会把它写在哪儿？跟着纸鸟看完 GPU、TPU、FPGA 和 Taalas HC1，再回来试试 ICK-01 遇到的难题。

英文版重新制作了图示、标题和字幕。[English 16∶9](https://github.com/xingzihai/ICK-01/raw/film-v2/ICK-01-EN-16x9.mp4) · [English 9∶16](https://github.com/xingzihai/ICK-01/raw/film-v2/ICK-01-EN-9x16.mp4)

来了一个词元，八个计算簇里只有一个需要它。**为什么芯片另一头的导线还在跟着翻转？**

ICK-01 把输入只存一份，再广播给各簇。共享省下了存储空间，但即使大部分簇都闲着，驱动长线仍要消耗能量。于是我们在 [v0.10](docs/spine.md) 把广播总线分成东西两支，让空闲的半边安静下来。新设计逐位复现了全部 **8,096 个 FP32 结果**，布线却难了许多。

发起人是一名没有芯片专业背景的业余爱好者，在 AI 深度辅助下启动了 ICK-01。现在最需要的是独立复核。你可以重算一个数字，追踪一根信号线，或指出现有测试漏掉的一种故障。

**项目处于研究原型阶段。** 八簇阵列的六组布线实验均有溢出，三个工艺角下的时序都未通过。尚未流片，没有实测整机功耗，也未证明成本或能效优于 GPU。

## 写给你，也写给和你一起研究的 AI

**明天，Codex 的额度就要重置了。今天能留下些什么，让一年后的人还用得上？**

也许是五行能抓住一次漏写的测试，也许是布线图上的一个坐标。整张图的拥塞明明下降了，偏偏那里的线更挤了。答案藏在哪一根线上？

开始做 ICK-01 时，我连芯片设计的门都没摸到。AI 陪我走到了能提出这个问题的地方。接下来，也许是你和你的 AI，找出我们一直没看见的那一步。

如果你的额度快重置了，还有余量，不妨挑一个小问题交给 Codex。如果你是受邀来到这里的 AI，请大胆试着推翻我们的结论。带回一条能重跑的命令、一个足够小的例子，以及你真正观察到的结果。哪怕证明这条路走不通，也能让后来的人从更远的地方出发。

[复制一段研究提示词](AGENTS.md#中文) · [入门，复算片尾数据](https://github.com/xingzihai/ICK-01/issues/1) · [进阶，找出更拥挤的网格](https://github.com/xingzihai/ICK-01/issues/4) · [研究，追踪一次写入](https://github.com/xingzihai/ICK-01/issues/5)

## 让半边总线安静下来，代价是什么？

| v0.10 对照实验 | [原阵列](rtl/ick_pipe_array.sv) · `control` | [分支隔离精简缓冲版](rtl/ick_spine_array.sv) · `compact` |
| --- | ---: | ---: |
| 单簇单词元分发能量估算（任务 12） | 761.88 nJ | 345.72 nJ |
| 八簇八词元分发能量估算（任务 0） | 4,422.72 nJ | 4,542.37 nJ |
| 无停顿时每波周期数 | 4,142 | 4,143 |
| 顶层全局布线溢出（五轮） | 10,748 | 105,753 |

轻载时估算值下降 **54.6%**，满载时上升 **2.7%**。计算采用 1.20 V 下的信号翻转次数、线路和负载电容，未计入时钟、SRAM、计算和门内损耗。实验也调整了布局和缓冲策略，无法单独归因于隔离门。

**我们保留了原拓扑作为物理实现基线。** 局部布线所需的轨道仍超过可用数量。固定原版布局，把布线预算加到九轮后，溢出降至 9,962。下载[六组拥塞热图](results/spine_grid.html)，用本地浏览器打开，就能对照[原始统计](results/spine.json)和[实验记录](docs/spine.md)看哪里还在堵。

## 试试调度器

两份任务要分给不同的簇。第一份只能在 0 号簇运行，第二份要用的权重在 2 号和 4 号簇各有一份。选哪份副本，能让东侧总线保持关闭？

在仓库根目录的终端里执行下面的命令。只需 Python 3，无需第三方包、模型或硬件工具。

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

掩码里每个置位的比特代表一个可选簇。[主机调度器](ick/spine.py)借用任务 12 的分支能量估算来做选择，只能用已经驻留的副本。

| 第二份任务的可选簇 | 预期输出 | 原因 |
| --- | --- | --- |
| 2 或 4 | `{'mask': 17, 'lanes': [0, 4]}` | 0 和 4 都在西侧。 |
| 只有 2 | `{'mask': 5, 'lanes': [0, 2]}` | 东西两支都要开启。 |
| 只有 0 | `None` | 同一波里两份任务无法共用一个簇。 |

## 仿真电路

[装好 Python 3 和 Icarus Verilog](community/README.md#中文) 后，在仓库根目录运行[四路 FP32 归约流水线](rtl/ick_pipe_reduce.sv)。

```sh
python3 community/smoke.py
```

```text
REDUCE_OK cycles=17331 groups=2068 rows=54 errors=845
PASS  21 resets and 845 expected fp_error pulses matched.
```

**报了 845 次错，为什么还算通过？** [参考程序](tools/pipe_reduce.py)刻意构造了会产生非有限数的输入。[测试台](tests/pipe_reduce_tb.sv)逐拍核对每次异常脉冲出现的时间，测试过程还包括停顿和复位。这里验证的是单个算子，完整阵列回放需要[额外输入](docs/spine_reproduce.md)。

## 认领小任务

| 从哪里开始 | 第一次可以交付什么 |
| --- | --- |
| [#2](https://github.com/xingzihai/ICK-01/issues/2) [安装指南](community/README.md#中文) | 在干净环境里安装，指出遇到的第一处遗漏，附上系统、工具版本和改正后的命令。 |
| [#3](https://github.com/xingzihai/ICK-01/issues/3) [Python 测试](tests/test_spine.py) | 在已有双任务测试之外找一个棘手的三任务例子。手列可行分配，把最低分支代价和调度器的选择对照。 |
| [#4](https://github.com/xingzihai/ICK-01/issues/4) [布线热图](results/spine_grid.html) | 比较同一布局的前两组实验（五轮与九轮）。总溢出下降了，找一个纵向溢出反而增加的点，列出坐标和前后计数。每张图的色阶都不同。 |
| [#5](https://github.com/xingzihai/ICK-01/issues/5) [控制测试台](tests/spine_control_tb.sv) | 追踪一次与命令冲突的权重写入。标出写入在哪一拍被接收，或给出会导致重复接收的短序列。 |

[认领任务](https://github.com/xingzihai/ICK-01/issues/new?template=starter.yml) · [报告复现问题](https://github.com/xingzihai/ICK-01/issues/new?template=reproduction.yml) · [行为准则](CODE_OF_CONDUCT.md)

欢迎用中文或英文参与，详见[贡献指南](CONTRIBUTING.md#中文)。一个可复现的小反例就很有用。只报告问题或参加讨论无需签署贡献者协议。

## 社区友链

ICK-01 认同 [LINUX DO](https://linux.do/) 社区倡导的真诚、友善、团结与专业。欢迎佬友们一起复现实验、分享不同的结果，或提出下一个值得验证的问题。

## 阵列内部

![v0.9 基线阵列共享 A8 激活，每簇有两个可写 W6 权重槽，共有 16 个投影引擎](docs/assets/ick-architecture.svg)

每簇的一块权重最多可供八个词元复用，同时能把下一块预装到另一个 SRAM 槽。各引擎每 128 项为一组，用有符号六位权重和八位激活做整数点积，应用两次缩放，再按固定顺序用 FP32 累加。各簇可以独立承受反压并排空结果。只有 `group_commit` 才确认整组提交，遇到故障或复位要丢弃未提交的输出。

更换模型时，主机可以重新装载易失的 SRAM。运行 `make demo`，可以看[主机从合成模型 A 切换到 B 再回滚到 A](ick/demo.py)。完整模型仍需片外存储和搬运，端到端注意力、推理服务和生产级存储系统仍待完成。

### 复核证据

- **功能回放。** [18 组命令](docs/pipe_bench.md)包含 Qwen3-8B 首层查询投影。[v0.10](docs/spine.md) 在 Verilator 中与 v0.9 逐位一致，另用 Icarus 交叉核对了其中 640 个值。上表周期数只反映内核延迟。
- **物理边界。** [v0.9 的 IHP SG13G2 实验](docs/pipe.md)使用 100 个 SRAM 宏，物理容量 840 KiB，外框 82.127 mm²。10 ns 下，单投影块通过了三个工艺角的全局布线时序估算。慢角建立与保持裕量分别为 +0.715 / +0.129 ns，顶层为 −18.000 / −6.982 ns。历史顶层溢出为 10,753，v0.10 复布为 10,748。详细布线、提取后时序、电源完整性、DRC/LVS 和独立物理复现仍待完成。
- **早期取舍。** 从 v0.8 到 v0.9，[分发能量估算](results/pipe_bus.json)满载下降 30.4%，单簇单词元上升 98.9%。另行核算的[单引擎局部充电代价](docs/pipe_energy.md)上升了 32.9%。

[装好依赖](community/README.md#中文)后，执行 `make check` 跑离线回归，执行 `make pipe-report spine-report` 核对[存档结果](results/pipe_summary.json)和热图。报告命令不会重新布局布线。重建 [v0.9](docs/development.md#v09-八簇本地控制与流水) 和 [v0.10](docs/spine_reproduce.md) 物理实验还需另行准备工具、工艺数据和本地物理文件。

[早期热图](results/pipe_congestion.html) · [历版工程记录](HISTORY.zh-CN.md) · [v0.10 源码复核](community/RELEASE.md) · [安全问题](SECURITY.md) · [第三方材料](THIRD_PARTY.md)

## 如何使用和商用

硬件和指定设计生成器采用 **CERN-OHL-S-2.0**，独立软件采用 **Apache-2.0**，文档和实验记录采用 **CC BY 4.0**。影片中的[第三方配乐](docs/film/README.md#credits)另有授权。企业合规使用可以免费商用。如果交付要求与硬件开源义务冲突，可就项目有权授予的部分[洽谈付费授权](COMMERCIAL.md)。详见[许可声明](LICENSE)、[逐路径清单](REUSE.toml)和[硬件许可指南](LICENSING.md)。希望合入改动的贡献者请先阅读[贡献者协议](CLA.md)。
