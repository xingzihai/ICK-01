# 八个计算簇共用的真实激活样本

[导出器](../tools/shared_fixtures.py)为共享和独立缓存提供相同的输入与参考输出。它选择 Qwen3-8B 第 0 层 Q 投影的前 128 行。簇 c 计算第 16c 至 16c+15 行，八个簇权重各不相同。所有簇读同一串连续 32 个词元的输入，取自[上一版真实样本](array_fixtures.md)的第 0 块。输入是第 0 层 RMSNorm 输出的 A8 码和 FP32 缩放。

| 数组 | 形状 | 元素 | 顺序 |
|---|---|---|---|
| q | 8 × 16 × 32 × 128 | INT8 容器内的 W6 补码值 | 簇、输出行、组、组内通道 |
| s | 8 × 16 × 32 | FP16 | 簇、输出行、组 |
| a | 32 × 32 × 128 | INT8 | 词元、组、组内通道 |
| t | 32 × 32 | FP32 | 词元、组 |
| y | 8 × 32 × 16 | FP32 | 簇、词元、输出行 |

五个数组均为小端、C 连续布局。A 仅保存一份，含缩放共 135,168 B。八份 W 的编码载荷共 401,408 B，NPZ 中每个六位权重占一字节，便于软件检查。每个输出按 128 对整数求点积，FP32 先乘权重缩放，再乘激活缩放。32 组从首组开始依次做 FP32 加法，保留每一步舍入。结果是 4,096 个量化参考值。此处没有重新计算相对 BF16 模型的质量。

## 数据校验

- 读取原始 v0.5 样本前，校验其摘要并重算 FP32 参考值。激活与缩放和第 1 块逐字节相同。前两个新簇的权重、缩放以及 1,024 个结果均与 v0.5 的对应数据逐字节相同。
- 原始 W6 包检查清单、文件长度、SHA-256、镜像目录、CRC 和缩放范围。部署镜像检查索引摘要、文件长度、首轮描述符及首轮 3,211,264 字节的 SHA-256。只读取涉及的第一轮，完整镜像的全量核对见[阵列工程报告](array.md)和 `make array-image`。
- 直接从 DMA 位流按最低位优先顺序拆出六位有符号整数。独立解开 ICK6 记录的高低位平面，逐字节比较每一位权重和缩放。输出样本先临时写入并重读校验，再发布文件及[结果清单](../results/shared_fixtures.json)。

## 离线复现

工作区已有 v0.5 的真实样本、W6 分包和部署镜像。新环境先按[开发说明](development.md)生成这三项。导出和单元测试均只需要 Python 和 NumPy。单元测试不依赖本地模型。

```bash
python3 -m tools.shared_fixtures --real build/array/real.npz \
  --packed build/qwen3-8b-w6 --directory build/array/decode \
  --out build/shared/real.npz --report results/shared_fixtures.json
python3 -m unittest discover -s tests -p test_shared_fixtures.py -v
```

参数默认为上述路径。Python 中调用 `tools.shared_fixtures.load()` 返回 q、s、a、t、y。读取时重新检查 NPZ 摘要和 FP32 参考值。
