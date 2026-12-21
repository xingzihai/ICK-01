# Third-party materials · 第三方材料

ICK-01's public and commercial licenses cover only rights the project can grant.
Third-party materials retain their own terms. A file hash identifies a specific
input and grants no permission to redistribute it.

ICK-01 的公开许可和商业授权只涵盖项目有权授予的权利。第三方材料沿用各自条款。
文件哈希用于确认输入版本，不代表取得了再分发许可。

## Included in the source tree · 仓库已包含

- [Input manifests](configs/) record upstream filenames, sizes where available
  and checksums. [Experiment reports](results/) include model and cell names,
  selected library parameters, measurements from software and simulation,
  estimates, artifact hashes and layout visualizations.
- [The 12-line probe](examples/probe.txt) was written for this project.
  [The array fixture report](results/array_fixtures.json) records 32 token IDs
  from that text. [The generator](tools/array_fixtures.py) selects zero-based
  lines 4 and 5 and runs the external tokenizer.
- [The SRAM simulation models](rtl/array_sram.sv) describe the behavior
  assumed by ICK-01 for three FakeRAM shapes. [The SG13G2 RTL
  generator](tools/silicon_rtl_source.py) adapts project RTL and connects
  named ports on external IHP macros. The macro implementations are external.

仓库包含[输入清单](configs/)中的文件名、校验值和部分文件大小，以及[实验报告](results/)
中的模型与单元名称、部分库参数、软件实验与仿真结果、估算、产物哈希和布局示意图。
[阵列样本报告](results/array_fixtures.json)中的 32 个词元编号来自项目自编的
[12 行测试文本](examples/probe.txt)。[生成器](tools/array_fixtures.py)选取第 5、6 行，
使用外部分词器编码。[SRAM 仿真模型](rtl/array_sram.sv)描述项目对三种 FakeRAM 的行为假设。
[SG13G2 生成器](tools/silicon_rtl_source.py)改写项目自身 RTL 并连接 IHP 宏端口，宏实现需另行获取。

## External inputs · 需另行获取

| Input / 输入 | Source and scope / 来源与用途 |
| --- | --- |
| Qwen3 | [ModelScope 0.6B](https://modelscope.cn/models/Qwen/Qwen3-0.6B) and [8B](https://modelscope.cn/models/Qwen/Qwen3-8B) supply the optional checkpoints and tokenizers used by [tools/models.py](tools/models.py). Both upstream model cards list Apache-2.0 ([0.6B](https://huggingface.co/Qwen/Qwen3-0.6B), [8B](https://huggingface.co/Qwen/Qwen3-8B)). 整模实验用的权重、原始模型配置和分词器从 ModelScope 另行下载。两份官方模型卡均标注 Apache-2.0。 |
| IHP SG13G2 | [IHP Open PDK](https://github.com/IHP-GmbH/IHP-Open-PDK) · [License](https://github.com/IHP-GmbH/IHP-Open-PDK/blob/main/LICENSE) · [OpenROAD platform](https://github.com/The-OpenROAD-Project/OpenROAD-flow-scripts/tree/master/flow/platforms/ihp-sg13g2). [The manifest](configs/sg13g2.json) pins the IHP commit and records separate hashes for OpenROAD scripts. [The downloader](tools/silicon_pdk.py) checks both sets. IHP 工艺库、标准单元、SRAM 视图和 OpenROAD 平台脚本单独获取。清单固定 IHP 提交，另以哈希校验平台脚本。 |
| Nangate45 / FakeRAM45 | [OpenROAD platform](https://github.com/The-OpenROAD-Project/OpenROAD-flow-scripts/tree/master/flow/platforms/nangate45) · [Platform license](https://github.com/The-OpenROAD-Project/OpenROAD-flow-scripts/blob/master/flow/platforms/nangate45/LICENSE). Earlier mapping and routing studies use external Liberty, LEF and extraction files. Check file-specific notices, including the legacy header in the Nangate Liberty file, before redistribution. 早期实验所用的时序库、物理抽象和寄生参数提取规则需另行获取。再分发前请同时核对平台许可与各文件声明，尤其是 Nangate 时序库的旧版页眉。 |
| Software / 软件 | [Base packages](requirements.txt) · [Model packages](requirements-models.txt) · [Build and tool notes](docs/development.md). Install Python packages, Icarus Verilog, Verilator, Yosys/ABC, OpenSTA and OpenROAD separately as needed. 按实验需要另行安装 Python 依赖、仿真器、综合、时序和布局布线工具。 |

## Local artifacts · 本地生成物

Keep local build outputs separate from a source release. For example,
[model packing](tools/models.py) can copy the tokenizer and model configuration
and export weight slices or quantized images. [Gate simulation](tools/array_rtl.py)
can generate `cells.v` from Liberty. [Bank verification](tools/silicon_bank.py)
and [reduction tests](tools/pipe_reduce.py) create modified `functional.v`
files from IHP standard-cell Verilog. Review the actual contents and applicable
upstream notices before distributing any such output, including in an archive.

源码发布时请将本地构建产物分开处理。例如，模型打包会复制分词器和模型配置，
并可生成权重切片或量化镜像。门级仿真能从 Liberty 生成 `cells.v`，
存储体和归约验证会基于 IHP 标准单元 Verilog 生成修改版 `functional.v`。
单独发布这些产物或把它们放进压缩包前，请逐项核对实际内容与上游许可和声明。

## Paper and Silicon · 纸与硅

The [film guide](docs/film/README.md) links to four MP4s in English and Chinese on a separate media branch. The source tree includes the original covers and subtitle files under [CC BY 4.0](LICENSES/CC-BY-4.0.txt) to the extent rights are held. Credit ICK-01 contributors, the title, the [project](https://github.com/xingzihai/ICK-01) and the license, and note edits.

The music cut includes *We Never (Remix) / 若如初见*. The maintainer has confirmed permission to distribute the film with the music. Rights in the recording and composition remain with their holders. The [audio source notes](https://github.com/xiaominggpT7890/vibe-bgm-skill/blob/main/MUSIC.md) document provenance, not a grant to reuse the track. No project license covers the music.

The geometry and diagrams are explanatory models created for the project. The footage includes text rendered using [Noto CJK](https://github.com/notofonts/noto-cjk) and [Ubuntu fonts](https://design.ubuntu.com/font). No model weights, font files, third-party footage or PDK files are bundled with the film. Company names identify the architectures discussed. No manufacturer endorsement is implied.

[影片指南](docs/film/README.md)链接到独立媒体分支的中英文四个 MP4。封面和字幕按 CC BY 4.0 提供。发起人已确认取得《We Never (Remix) / 若如初见》随影片公开分发的授权。音乐权利仍归原权利人，不属于项目开源许可范围。音源说明仅记录出处。仓库未提供独立音轨、模型权重、字体文件、厂商影像或工艺库。
