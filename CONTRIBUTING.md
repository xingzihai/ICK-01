# Contributing · 参与 ICK-01

[中文](#中文) · [Starter tasks](README.md#pick-a-task) · [First RTL simulation](community/README.md) · [Code of conduct](CODE_OF_CONDUCT.md)

English and Chinese are welcome. Reports and discussion need no agreement or pull request. Treat other contributors respectfully and challenge results with evidence. Use [private reporting](SECURITY.md) for security concerns.

## Start with one observation

1. Search [existing issues](https://github.com/xingzihai/ICK-01/issues) for the file or experiment. To pick up a task, comment with the case you will check and what you plan to bring back.
2. If no one has started your topic, [take a starter task](https://github.com/xingzihai/ICK-01/issues/new?template=starter.yml). For another question, test or independent reproduction, open a [design discussion](https://github.com/xingzihai/ICK-01/issues/new?template=design.yml). For example, “I’ll check whether the scheduler can keep three tasks on one branch. I’ll compare its choice with all legal assignments and post the masks and costs.”
3. If a run fails or differs, file a [reproduction issue](https://github.com/xingzihai/ICK-01/issues/new?template=reproduction.yml). Include `git rev-parse HEAD`, OS, tool versions, the smallest command, relevant seed or synthetic inputs, and the first expected and observed values with units. For the [smoke test](community/README.md), 845 error pulses are expected. A pulse one cycle late matters even if the count matches.

Share only details cleared for publication. Redact personal paths, private identifiers and credentials. A short explanation or a minimal counterexample can settle a question without changing the design.

## Pull requests

1. Work in a branch based on `main`. Open a PR to `main` from your fork or an authorized branch. Start from a specific commit. Keep one hypothesis per change. For RTL, state the handshake and reset behavior, include a regression and distinguish bit accuracy from timing. For physical results, record the baseline, clock, corners, routing stage and what worsened. Label any estimates. Do not present a partial run as signoff.
2. Preserve notices and add a dated description of changes to covered designs. Check [file licenses](REUSE.toml). Stage source files explicitly. Run `python3 community/check_release.py --refresh` after staging added or removed files and stage the resulting `community/source-files.txt`. Run the [offline checks](#offline-checks) and describe skips. Changes to fingerprinted inputs need corresponding evidence or a clearly labeled new experiment. Do not weaken a hash check to make an old result pass.
3. Disclose significant AI assistance, external sources and their licenses. Check [third-party boundaries](THIRD_PARTY.md). Keep models, PDKs, keys, raw logs and customer material out of submissions.
4. For material to merge, read [CLA v1.0](CLA.md). Each author who agrees posts this statement from their own account in the PR conversation, replacing both placeholders.

> I accept the ICK-01 Contributor License Agreement v1.0 for my contributions in PR #NUMBER through commit FULL_SHA. I have authority to grant these rights.

The extra permission enables paid proprietary sublicensing without an automatic revenue share. It is separate from your rights to use or distribute ICK-01. Reports and discussion need no agreement. If you lack authority, restrict your submission to a description of the problem. For organizational work, arrange verification of the represented entity and authority privately before acceptance. Do not post identity documents.

**[Maintainer checklist](community/MAINTAINING.md)** Check each author's confirmation against the final submitted changes. Record the PR, account, comment permalink, confirmed commit, CLA version and any privately verified authority before merging. Reconfirm new material. Require documented permission for any excluded component or omit it. Passing CI, a DCO sign-off or a ticked box alone does not give relicensing rights.

## Offline checks

After [installing the dependencies](community/README.md) on Ubuntu 24.04, run these from the repository root with Python 3.11+. The last line helps spot unexpected changes to recorded evidence. A clean checkout skips one test that requires an external netlist and timing library. See the [v0.10 reproduction guide](docs/spine_reproduce.md) for the scope of each check.

```sh
python3 community/check_release.py
python3 community/film_check.py
python3 community/smoke.py
make PYTHON=/usr/bin/python3 check pipe-report spine-report
git diff HEAD -- results
```

## 中文

可以用中文或英文参与。只复现问题、报告结果或讨论想法，无需签署协议。请遵守[行为准则](CODE_OF_CONDUCT.md)，用数据讨论分歧。安全问题请走[私密报告渠道](SECURITY.md)。

### 先带回一个观察结果

1. 从[小任务](README.zh-CN.md#认领小任务)里挑一个感兴趣的，按文件名或实验名[搜索已有议题](https://github.com/xingzihai/ICK-01/issues)。已有讨论时直接留言，写明想核对的案例和准备交付的结果。
2. 还没有对应议题时，可以直接[认领小任务](https://github.com/xingzihai/ICK-01/issues/new?template=starter.yml)。其他问题、测试想法或独立复现可以发起[设计讨论](https://github.com/xingzihai/ICK-01/issues/new?template=design.yml)。例如，“我想看看调度器能否把三份任务都放在同一侧。我会枚举所有合法分配，贴出掩码和代价，与调度结果对照。”
3. 运行失败或结果有差异时，提交[复现问题](https://github.com/xingzihai/ICK-01/issues/new?template=reproduction.yml)。附上 `git rev-parse HEAD` 的输出、系统和工具版本、最简命令、相关随机种子或合成输入，给出第一处差异的预期值、实际值和单位。[首个仿真](community/README.md#中文)会出现 845 次预期异常。即使总数一致，某次脉冲晚了一拍也值得报告。

只分享可以公开的内容，隐去个人路径、私密标识和凭证。简短的说明或最小反例就能帮助判断问题，无需先改设计。

### 提交改动

1. 从 `main` 建立工作分支，在自己的分叉或有权限的分支中修改，向 `main` 提交 PR。一次验证一个假设。写清提交版本、命令、工具版本、预期与实测。硬件改动补上握手、复位和逐位回归。物理实验注明基线、时钟、工艺角、布线阶段和退化项，区分估算与签核。
2. 保留原声明，给受覆盖的硬件修改标注日期和内容。核对[文件许可](REUSE.toml)，按文件暂存。增删文件后用 Python 3.11 或更高版本执行 `python3 community/check_release.py --refresh`，再暂存 `community/source-files.txt`。按[上方命令](#offline-checks)跑离线检查，说明跳过项。修改带指纹的设计后须更新相应证据或另建实验，不要放宽校验条件。
3. 说明实质性 AI 辅助、外部来源及许可，遵守[第三方边界](THIRD_PARTY.md)。禁止上传模型、工艺库、密钥、原始日志或客户材料。
4. 希望合入的每位作者先阅读 [CLA v1.0](CLA.md)。同意后用自己的账号在 PR 评论中逐字引用上方英文声明，替换 PR 编号和完整提交哈希。新增贡献须重新确认。授权包括收费闭源转授权，没有自动收入分成。组织身份和权限另行私下核实。无授权时请只描述问题。

[维护者合入前](community/MAINTAINING.md)逐人核查，留存账号、评论链接、PR、提交、协议版本和授权依据，核实第三方材料。CI 通过、勾选框或普通签名均不能替代明确授权。

在 Ubuntu 24.04 上[安装依赖](community/README.md#中文)后，在仓库根目录执行[离线检查](#offline-checks)。干净检出会跳过一项需要外部网表和时序库的测试。最后一行用来检查存档结果有无意外变化。各项检查的范围见 [v0.10 复现指南](docs/spine_reproduce.md)。
