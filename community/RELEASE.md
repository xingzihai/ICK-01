# ICK-01 v0.10 · Source review / 源码复核

These notes describe the current research snapshot. No hardware release or fabrication milestone is implied. 本文说明当前源码和实验范围，项目尚未流片。

## What can I check? · 我能复现什么？

| Level · 层级 | Inputs · 输入 | Result · 证据 |
|---|---|---|
| [Paper and Silicon / 纸与硅](../docs/film/README.md) | Python 3.11+ | Recalculate light and full load changes, bar count and the overflow ratio. 复算两组能量变化、热柱数量和总溢出倍数。 |
| [First operator / 首个算子](README.md) | Python, Icarus Verilog | Replay 17,331 cycles of the v0.9 reduction pipeline. All 845 injected error pulses are expected. 重放归约流水线，核对每次预期异常。 |
| [Offline checks / 离线检查](../CONTRIBUTING.md#offline-checks) | GNU Make, Yosys, NumPy, SciPy, Icarus Verilog | Test the host, tile and v0.10 control across 256 masks with simplified children. Check both archived reports. 验证主机、计算块和简化子模块下的顶层控制，复核存档数据。 |
| [Full replay and implementation / 完整回放与物理实现](../docs/spine_reproduce.md) | [External inputs / 外部材料](../THIRD_PARTY.md) and reconstructed [v0.9 baseline / 基线](../docs/development.md#v09-八簇本地控制与流水) | Separate experiments. Neither a full-model replay nor fresh physical implementation runs in CI. 完整模型和布局布线需另行准备和运行。 |

Use the [setup guide](README.md) first. Run from the repository root. 请按[入门说明](README.md#中文)安装依赖，在仓库根目录执行。

```sh
python3 -S community/film_check.py
python3 community/check_release.py
python3 -S community/smoke.py
make PYTHON=/usr/bin/python3 check pipe-report spine-report
```

A clean checkout skips one test that needs an external mapped store and Liberty file. The [source inventory](source-files.txt) includes code, results, the cover and captions. The two MP4s are optional, hosted on a separate branch. No model weights, PDKs, tool binaries, generated netlists or local evidence bundles are included. See [licenses](../LICENSING.md) and [contribution terms](../CONTRIBUTING.md).

干净检出会跳过一项需要外部存储网表和 Liberty 库的测试。[源码清单](source-files.txt)包含代码、存档结果、封面和字幕。两版影片另存于独立分支。源码不含模型权重、工艺库、工具二进制、生成的网表或本地证据包。另见[许可](../LICENSING.md)和[参与方式](../CONTRIBUTING.md#中文)。

## Engineering decision · 工程结论

The [v0.10 split-bus implementation](../rtl/ick_spine_array.sv) matched 8,096 recorded FP32 values, with one extra cycle per unstalled wave. The [original topology](../rtl/ick_pipe_array.sv) remains the physical baseline. The compact variant reduces estimated distribution energy for job 12 but increases it for job 0. [Every run](../docs/spine.md) has routing overflow and negative timing slack. The isolated engine's earlier detailed-route attempt was incomplete. There is no measured system power, signoff or demonstrated GPU cost advantage.

v0.10 的分支隔离版本逐位匹配存档的 8,096 个 FP32 结果，无停顿时每波多一拍。原版仍是物理基线。精简版降低任务 12 的分发能量估算，任务 0 的估算却上升。六组实验都有布线溢出和时序违例。早先单引擎详细布线未完成。尚无整机功耗实测、生产签核或优于 GPU 的成本证据。
