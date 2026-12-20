# ICK-01 v0.9.0-rc.1 · Source candidate / 源码候选版

**Draft release notes.** The version identifies a packaging candidate for the existing v0.9 research baseline. It does not indicate a public release, tag, manufacturing milestone or a new physical run.

**发布说明草稿。** 版本号用于标记 v0.9 研究基线的源码候选包。这里没有新增物理实验，也不表示已发布、打标签或批准流片。

## Included · 收录范围

- [Eight-cluster RTL](../rtl/ick_pipe_array.sv), verification, scheduling studies, implementation scripts, [host model tools](../ick/) and [recorded evidence](../results/pipe_summary.json) from the v0.9 baseline. 包含八簇 RTL、验证、调度研究、物理实现脚本、主机工具与结果摘要。
- [First operator](README.md), [architecture diagram](../docs/assets/ick-architecture.svg), [English](../README.md) and [Chinese](../README.zh-CN.md) guides, [earlier work](../HISTORY.zh-CN.md) and [file licenses](../REUSE.toml). 新增入门实验、架构图、双语首页与许可清单，保留旧版技术记录。
- No weights, proprietary process inputs, tool binaries or local physical archives. See [external dependencies](../THIRD_PARTY.md). Model switching is a host demonstration. SRAM stores replaceable tiles. 本包不含模型权重、受限工艺数据、工具二进制和本地物理证据包。模型切换为主机演示，片上 SRAM 驻留可更换的权重块。

## Reproduction · 复核

Run the [setup instructions](README.md) on Ubuntu 24.04. The inventory check needs Python 3.11+. The first two commands do not need NumPy or SciPy.

```sh
python3 community/check_release.py
python3 community/smoke.py
make PYTHON=/usr/bin/python3 check pipe-report
```

The smoke test replays 17,331 cycles. One unit test requires an external mapped netlist and timing library and skips on a clean checkout. The report command checks stored evidence. Independent full-array replay and layout reconstruction need [additional inputs](../docs/development.md#v09-八簇本地控制与流水). References in historical notes to separate physical packages describe local experiments. They are not part of this candidate.

请先按[入门指南](README.md#中文)准备依赖。清单检查要求 Python 3.11 及以上。首项仿真重放 17,331 拍。干净检出会跳过一项依赖映射网表和时序库的单元测试。报告检查使用已存档数据。完整阵列重放和物理重建另需外部输入。历史记录中提及的独立物理包仅供本地实验。

## Unresolved · 尚未解决

Eight-cluster routing overflow and negative slack remain. A later detailed-routing attempt on the isolated engine stopped before completion. No clean final DRC or extracted full-chip timing result is claimed. Low-occupancy distribution energy, local switching and area all require work. [Engineering evidence](../docs/pipe.md) includes regressions. No production readiness, measured energy advantage or freedom to manufacture is implied.

八簇布线仍有溢出和负裕量。后续单投影块详细布线尝试已在完成前停止，未取得最终零违规或整芯片提取后时序结果。低占用率分发开销、局部充电和面积仍待降低。当前无生产签核、实测能效优势或量产权利保证。
