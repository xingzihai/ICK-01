# Paper and Silicon · 纸与硅

[![Paper and Silicon · One weight. Five AI chips.](cover-en.jpg)](https://github.com/xingzihai/ICK-01/raw/film-v2/ICK-01-EN-16x9.mp4)

| Edition · 版本 | Landscape · 横屏 | Portrait · 竖屏 | Captions · 字幕 |
| --- | --- | --- | --- |
| English | [16∶9 MP4](https://github.com/xingzihai/ICK-01/raw/film-v2/ICK-01-EN-16x9.mp4) | [9∶16 MP4](https://github.com/xingzihai/ICK-01/raw/film-v2/ICK-01-EN-9x16.mp4) | [English SRT](ICK-01-EN.srt) |
| [中文](cover.jpg) | [16∶9 MP4](https://github.com/xingzihai/ICK-01/raw/film-v2/ICK-01-16x9.mp4) | [9∶16 MP4](https://github.com/xingzihai/ICK-01/raw/film-v2/ICK-01-9x16.mp4) | [中文 SRT](ICK-01.zh.srt) · [English translation](ICK-01.en.srt) |

[Checksums / 校验值](https://github.com/xingzihai/ICK-01/raw/film-v2/SHA256SUMS.txt) · [Report a caption issue / 反馈字幕问题](https://github.com/xingzihai/ICK-01/issues/new?template=starter.yml)

**A 7 you will use a million times tonight becomes a 5 tomorrow. Where would you keep it?** Follow a paper bird from this small question to an eight-cluster routing problem. Each three-minute edition has its own on-screen titles, diagrams and captions, with music and no narration. Both include a selectable English track. Choose the SRT from the matching row for either aspect ratio. The English edition has its own ending cues.

**今晚用一百万次的 7，明早要改成 5，你会把它写在哪儿？** 纸鸟从一次乘法飞到八簇的布线难题。中英文均为三分钟，无旁白，图表与字幕按语言分别排版。两个版本的片尾字幕时间略有不同，横竖屏请使用对应语言那一行的字幕。若浏览器开始下载，保存后直接播放即可。

| Time | Try following one number · 跟着一个数字走 |
|---|---|
| 00:15 | Eight billion 4-bit weights take 4 GB if packed perfectly, before metadata. 只计算理想打包的权重，不等于每次解码的实际流量。 |
| 00:31 | With inputs (2, 3), replacing (4, 7) with (4, 5) changes 29 to 23. 输入保持不变，换一个权重再算一次。 |
| 00:44 | [GPU batching](https://developer.nvidia.com/blog/mastering-llm-techniques-inference-optimization/) can share reads across requests. 合批可摊薄读取开销，也可能增加等待时间。 |
| 01:03 | [TPU arrays](https://docs.cloud.google.com/tpu/docs/system-architecture-tpu-vm) reuse data locally. [Padding](https://docs.cloud.google.com/tpu/docs/performance-guide) can reduce utilization. 相邻单元复用输入，形状不合适时有时需补零。 |
| 01:21 | [FPGA logic and interconnect](https://docs.amd.com/r/en-US/ug1291-viv/FPGA-Architecture) can be reconfigured. 可写存储允许换权重，不必每次重配逻辑。 |
| 01:39 | [Taalas HC1](https://taalas.com/the-path-to-ubiquitous-ai/) hardwires a base model and allows adaptation. 区分固定基座与少量可调参数。 |
| 02:00 | ICK-01 reloads two volatile weight slots per cluster. 片上只驻留局部权重，完整模型仍需片外存储。 |
| 02:18 | [Eight clusters](../spine.md) share one input. Compare both loads before judging the split. 同时看轻载与满载，检查广播分支隔离的收益与代价。 |
| 02:36 | Look for the red columns on the [routing map](../../results/spine_grid.html). 在本地打开热图，选择分支隔离与精简缓冲，找出溢出集中的地方。 |

## Check the ending

From the source root with Python 3.11+ · 复算片尾数据，在源码根目录执行，无需安装依赖

```sh
python3 -S community/film_check.py
```

```text
v0.10   control -> compact   |   Estimated input distribution only
02:29  Job 12   1 cluster  x 1 token   761.88 -> 345.72 nJ (-54.62%)
02:33  Job  0   8 clusters x 8 tokens  4,422.72 -> 4,542.37 nJ (+2.71%)
02:36  Preferred directions   105,504 in 191 bins
02:41  All directions (logs)  10,748 -> 105,753 (9.84x)
```

The [script](../../community/film_check.py) reads [job energies and routing logs](../../results/spine.json) and [grid data](../../results/spine_grid.json). Each bar represents one bin with positive preferred-direction overflow, counting a bin only once if both directions overflow. The router log also includes other directions. Both runs use five iterations. Placement and buffering changed too. These estimates omit clock, memory, compute and gate-internal energy. No silicon has been fabricated.

[脚本](../../community/film_check.py)读取任务能量、布线日志摘要与网格。热柱只看金属层首选方向，横纵都有溢出的网格只计一根。总数取日志，包含其他方向。两版均运行五轮，布局和缓冲也有变化。分发估算不含时钟、存储、计算和门内能量。尚未流片。

[Report a discrepancy / 报告差异](https://github.com/xingzihai/ICK-01/issues/new?template=starter.yml) with the timecode, run and first different value. 请附时间点、实验名称和第一处不同的数字。 [More ways to help / 更多参与方式](../../CONTRIBUTING.md)

## Credits

*Paper and Silicon* by ICK-01 contributors. The project created the explanatory models, animations and sound effects with AI assistance. The routing imagery uses the project's experiment data. Text and original artwork are available under [CC BY 4.0](../../LICENSES/CC-BY-4.0.txt) to the extent rights are held.

**Soundtrack** · *We Never (Remix) / 若如初见* · [source notes](https://github.com/xiaominggpT7890/vibe-bgm-skill/blob/main/MUSIC.md). The music is separately licensed for inclusion in this film. It is excluded from the project's licenses. No standalone track or rights to extract, remix or redistribute it separately are offered. See [third-party materials](../../THIRD_PARTY.md).

影片由项目发起人与 AI 协作制作，芯片造型用于讲解，布线可视化取自真实实验。片中使用《We Never (Remix) / 若如初见》。音乐权利由原权利方保留，项目的开源许可不覆盖该曲，也不提供单独音轨。复用原创图文时请保留作者、来源、许可及改动说明。
