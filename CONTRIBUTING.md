# Contributing · 参与 ICK-01

English and Chinese are welcome. [Run one RTL operator](community/README.md) or reproduce a failure before changing a large block. A report with a small synthetic case, command, tool versions and expected versus observed behavior is useful by itself. Treat other contributors respectfully and challenge results with evidence. Use [private reporting](SECURITY.md) for security concerns.

## Pull requests

1. Start from a specific commit. Keep one hypothesis per change. For RTL, state the handshake and reset behavior, include a regression and distinguish bit accuracy from timing. For physical results, record the baseline, clock, corners, routing stage and what worsened. Label any estimates. Do not present a partial run as signoff.
2. Preserve notices and add a dated description of changes to covered designs. Check [file licenses](REUSE.toml). Stage source files explicitly. Run `python3 community/check_release.py --refresh` after staging added or removed files and stage the resulting `community/source-files.txt`. Run the [offline checks](community/README.md), including `python3 community/check_release.py` with Python 3.11+. Describe skips. Changes to fingerprinted inputs need corresponding evidence or a clearly labeled new experiment. Do not weaken a hash check to make an old result pass.
3. Disclose significant AI assistance, external sources and their licenses. Check [third-party boundaries](THIRD_PARTY.md). Keep models, PDKs, keys, raw logs and customer material out of submissions.
4. For material to merge, read [CLA v1.0](CLA.md). Each author who agrees posts this statement from their own account in the PR conversation, replacing both placeholders.

> I accept the ICK-01 Contributor License Agreement v1.0 for my contributions in PR #NUMBER through commit FULL_SHA. I have authority to grant these rights.

The extra permission enables paid proprietary sublicensing without an automatic revenue share. It is separate from your rights to use or distribute ICK-01. Reports and discussion need no agreement. If you lack authority, restrict your submission to a description of the problem. For organizational work, arrange verification of the represented entity and authority privately before acceptance. Do not post identity documents.

**Maintainer checklist.** Check each author's confirmation against the final submitted changes. Record the PR, account, comment permalink, confirmed commit, CLA version and any privately verified authority before merging. Reconfirm new material. Require documented permission for any excluded component or omit it. Passing CI, a DCO sign-off or a ticked box alone does not give relicensing rights.

## 中文

可以用中文或英文参与。只复现问题、报告结果或讨论想法，无需签署协议。请尊重其他贡献者，用数据讨论分歧。安全问题请走[私密报告渠道](SECURITY.md)。

1. 从[首个实验](community/README.md)开始，一次验证一个假设。写清提交版本、命令、工具版本、预期与实测。硬件改动补上握手、复位和逐位回归。物理实验注明基线、时钟、工艺角、布线阶段和退化项，区分估算与签核。
2. 保留原声明，给受覆盖的硬件修改标注日期和内容。核对[文件许可](REUSE.toml)，按文件暂存。增删文件后用 Python 3.11 或更高版本执行 `python3 community/check_release.py --refresh`，再暂存 `community/source-files.txt`。执行同一命令去掉 `--refresh` 并跑离线检查，说明跳过项。修改带指纹的设计后须更新相应证据或另建实验。
3. 说明实质性 AI 辅助、外部来源及许可，遵守[第三方边界](THIRD_PARTY.md)。禁止上传模型、工艺库、密钥、原始日志或客户材料。
4. 希望合入的每位作者先阅读 [CLA v1.0](CLA.md)。同意后用自己的账号在 PR 评论中逐字引用上方英文声明，替换 PR 编号和完整提交哈希。新增贡献须重新确认。授权包括收费闭源转授权，没有自动收入分成。组织身份和权限另行私下核实。无授权时请只描述问题。

维护者合入前逐人核查，留存账号、评论链接、PR、提交、协议版本和授权依据，核实第三方材料。CI 通过、勾选框或普通签名均不能替代明确授权。
