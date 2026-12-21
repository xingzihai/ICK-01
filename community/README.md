# Run a real ICK-01 operator · 运行第一个 ICK-01 算子

[English](#english) · [中文](#中文)

## English

Use a checkout of `main`. The separate media branch is optional. With Python 3.11+ you can start with the figures from [Paper and Silicon](../docs/film/README.md) before installing the simulators.

```sh
git clone --single-branch --branch main https://github.com/xingzihai/ICK-01.git
cd ICK-01
python3 -S community/film_check.py
```

Start with the [four-lane FP32 pipeline](../rtl/ick_pipe_reduce.sv). It takes
integer dot products and two scales, then sums 32 groups for each lane.
The simulation runs offline using Python 3 and Icarus Verilog on Linux.
It needs no model weights, GPU, foundry design kit (PDK) or Python packages.

On Ubuntu 24.04, install the tools once. Run the last command from the
repository root.

```sh
sudo apt-get install python3 iverilog
python3 community/smoke.py
```

Expected output

```text
REDUCE_OK cycles=17331 groups=2068 rows=54 errors=845
PASS  21 resets and 845 expected fp_error pulses matched.
```

**Why 845 errors?** The test deliberately generates non-finite FP32 results.
The [testbench](../tests/pipe_reduce_tb.sv) checks the exact cycle of every
`fp_error` pulse, input readiness, row validity and each initialized lane.
It also exercises stalls and resets with work in flight. A mismatch exits
with a nonzero status. The [integer reference](../tools/pipe_reduce.py)
generates the inputs and expected values in a temporary directory. The test
checks the trace digest and counts against
[`new.rtl_trace`](../results/pipe_reduce.json) before simulation.

**Try a calculation by hand.** Find `if row==0` in the reference. Lane 1
alternates +524288 and −524288, with weight scale 2⁻²⁴ and activation scale 1.
Each pair contributes +1/32 and −1/32. After 32 groups the sum is exactly zero.
The four lanes write back 15–18 cycles after each group handshake.

For the wider offline checks, use the commands below. `make check` includes
the synthetic model switch and rollback demo, also available as `make demo`.
One test skips on a clean checkout because it needs a mapped store and a
Liberty timing library. `make pipe-report spine-report` checks the archived evidence, verifies the [six routing runs](../docs/spine_reproduce.md) and
regenerates [the summary](../results/pipe_summary.json). Timing and physical
signoff remain open. This command does not rerun place and route.

```sh
sudo apt-get install make yosys python3-numpy python3-scipy
make PYTHON=/usr/bin/python3 check pipe-report spine-report
```

## 中文

只取 `main` 即可，影片另存于独立分支。用 Python 3.11 及以上版本就能先复算[《纸与硅》](../docs/film/README.md)片尾的数字，无需安装仿真器。

```sh
git clone --single-branch --branch main https://github.com/xingzihai/ICK-01.git
cd ICK-01
python3 -S community/film_check.py
```

先跑一次[四路 FP32 归约流水线](../rtl/ick_pipe_reduce.sv)。每路接收整数点积，
分别乘上权重和激活的缩放系数，再累加 32 组。装好 Python 3 和 Icarus Verilog
就能在 Linux 上离线仿真，无需模型、GPU、工艺设计套件（PDK）或 Python 第三方包。

在 Ubuntu 24.04 上，第一行只需安装一次。第二行在仓库根目录执行。

```sh
sudo apt-get install python3 iverilog
python3 community/smoke.py
```

成功时会看到

```text
REDUCE_OK cycles=17331 groups=2068 rows=54 errors=845
PASS  21 resets and 845 expected fp_error pulses matched.
```

**为什么有 845 次错误？** 测试故意让部分计算产生非有限数。
[测试台](../tests/pipe_reduce_tb.sv)逐拍检查每个 `fp_error` 脉冲、输入就绪、
输出行有效信号以及已写入的各路数据，还会在流水线工作时施加反压和复位。
任何不符都会以非零状态退出。[Python 整数参考实现](../tools/pipe_reduce.py)
在临时目录生成输入和预期值。仿真前还会对照
[`new.rtl_trace`](../results/pipe_reduce.json) 核对轨迹摘要和计数。

**手算一次。** 在参考实现里找到 `if row==0`。编号 1 的通道交替送入
+524288 和 −524288，权重比例为 2⁻²⁴，激活比例为 1。相邻两组分别贡献
+1/32 和 −1/32，32 组累加后恰好为零。每组握手后的第 15 至 18 拍，
四路结果依次写回。更多细节见[归约流水线说明](../docs/pipe_reduce.md)。

继续运行下方离线检查。`make check` 包含合成模型切换与回滚演示，也可用
`make demo` 单独运行。干净检出缺少映射后的存储网表和 Liberty 时序库，
会跳过一项依赖它们的测试。`make pipe-report spine-report` 复核存档证据与[六组布线结果](../docs/spine_reproduce.md)，重新生成
[验收摘要](../results/pipe_summary.json)，不重新执行布局布线。
目前时序尚未收敛，物理签核尚未完成。

```sh
sudo apt-get install make yosys python3-numpy python3-scipy
make PYTHON=/usr/bin/python3 check pipe-report spine-report
```
