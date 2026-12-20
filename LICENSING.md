# Licensing ICK-01 · 许可说明

[License notice](LICENSE) · [File assignments](REUSE.toml) · [Third-party material](THIRD_PARTY.md) · [Alternative terms](COMMERCIAL.md)

The following is a practical guide. The unmodified licenses in [LICENSES](LICENSES/) govern.
The texts are pinned to [SPDX license-list-data v3.27.0](https://github.com/spdx/license-list-data/tree/v3.27.0/text) and checked by [the source checker](community/check_release.py).
The same public terms are available to individuals, universities and companies.

| Material · 内容 | License · 许可 | Typical paths · 示例 |
| --- | --- | --- |
| Hardware design and verification · 硬件设计与验证 | [CERN-OHL-S-2.0](LICENSES/CERN-OHL-S-2.0.txt) | `rtl/`, `formal/`, `constraints/`, `tests/*.sv`, `tests/*.svh`, selected design generators in `tools/` |
| Independent software · 独立软件 | [Apache-2.0](LICENSES/Apache-2.0.txt) | `ick/`, software tools, Python tests, build and CI scripts |
| Written material and results · 文档、图和实验记录 | [CC-BY-4.0](LICENSES/CC-BY-4.0.txt) | `docs/`, `results/`, guides and original test text |

[REUSE.toml](REUSE.toml) gives the exact assignments without changing the byte hashes used by the experiments.
Some Python files generate RTL, netlists or implementation constraints. Check the path before reusing one.
Running a tool does not by itself relicense its inputs or outputs. Follow the licenses on any copied or transformed material.
The fact that a dependency is external does not automatically make it an Available Component.

## Hardware reuse

- You may use the design commercially under CERN-OHL-S v2. Keep the applicable notices. When conveying modifications, add a dated description, retain required notices and apply the same license to the modified design as a whole, subject to the license's exceptions.
- Incorporating Covered Source into a larger work counts as modification. When making or conveying Products under §4, supply **each recipient** with the Complete Source or notify them of its Source Location. Include editable design sources, required installation and interface information and enough information to make or source and use any qualifying Available Components. Check §§1.7–1.9 and 3.2–4 before integrating third-party IP.
- If a recipient does not otherwise receive the modified source, follow the Source Location requirements, including the notice and reasonable expectation of easy access for anyone for at least three years. A restricted repository alone cannot serve that purpose. This project does not prescribe extra product labeling.
- Internal work does not automatically trigger publication to the world. Review the actual transfers to affiliates, contractors, fabs and customers. Section 5 covers certain development, testing and quality-assurance work under specific conditions. There is no general requirement to submit a pull request to ICK-01.
- The patent grant in §7 is limited. A license to this project cannot establish freedom to operate, title to every AI-assisted contribution or permission to distribute a foundry library.

## Software, documentation and names

Apache-2.0 permits commercial and proprietary use of the software within its scope. For redistribution, include the license, mark changed files and preserve applicable notices, including any required NOTICE attribution. For CC BY material, identify the creator and source, link the license, preserve applicable notices and indicate changes. For example, “ICK-01 contributors, *ICK-01 v0.9 projection array*, [repository](https://github.com/xingzihai/ICK-01), [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/), adapted with Chinese labels.”

The project makes no claim over unprotectable facts. Respect applicable name and trademark provisions, including CERN-OHL-S §8.2 and Apache §6. Do not suggest endorsement by the authors, CERN, foundries or model providers. No brand license is offered here.

## 中文指南

个人、学校和企业适用同一套公开条款。上表按文件划分范围，具体以 [REUSE.toml](REUSE.toml) 和各许可原文为准。部分 Python 脚本生成硬件、网表或约束，适用硬件许可。运行工具不会自动改变输入和输出的许可，复制或改写已有材料仍须遵守其条款。

- **硬件允许商用。** 原样分发须保留声明。分发修改版时，保留应有声明，写明修改日期和内容，并按 CERN-OHL-S 第 2 版授权修改后的整体，适用许可规定的例外。把受覆盖设计纳入更大作品也算修改。
- **回馈的对象首先是接收者。** 按第 4 条制造或交付产品时，向每位接收者交付完整源文件，或告知符合定义的源文件获取位置。包括适合继续修改的设计、必要的安装与接口信息。符合第 1.7 条的可用组件可保留自身条款，仍须给出足够的获取或制作及使用信息。第三方 IP 不会因单独采购就自动豁免。
- 接收者未另行获得修改版源文件时，须按第 1.9、3.2、3.3 和 4 条处理获取位置和声明。应有合理依据相信任何人都能方便地获取副本至少三年。仅给私有仓库地址不满足这一条件。本项目未另行指定产品标签要求。
- 内部研究不会自动要求向全世界公开，也不强制向本项目提交补丁。向关联公司、代工厂或外包方交付前须逐项核实。第 5 条对特定受托研发、测试和质量保证另有条件。第 7 条的专利授权有明确范围，不能据此认定没有第三方专利风险或所有 AI 辅助内容都可独占授权。
- **软件和文档可独立商用。** 再分发 Apache-2.0 软件时附许可、标注修改并保留适用声明及必要的 NOTICE 署名。复用 CC BY 4.0 文档和图时保留作者、来源、许可链接和相关声明，并注明改动。项目不对不受保护的事实主张专有权。名称使用遵守许可中的相关条款，不得暗示获得官方背书。

[OSI 硬件许可原文](https://opensource.org/license/cern-ohl-s-2.0) · [Apache 软件许可](https://www.apache.org/licenses/LICENSE-2.0) · [CC BY 法律文本](https://creativecommons.org/licenses/by/4.0/legalcode.en)
