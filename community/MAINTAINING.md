# Reviewing an ICK-01 contribution · 维护者检查表

[Contributing](../CONTRIBUTING.md) · [Conduct](../CODE_OF_CONDUCT.md) · [Security](../SECURITY.md) · [Reproduction scope](RELEASE.md)

## Triage · 处理议题

1. Route disclosure requests through the private process. Never ask for private details on an issue. For a regular report, ask for a revision, a small public example and the first difference. 秘密报告按安全政策私下处理。普通问题请提供版本、可公开的小样例和第一处差异。
2. Search for earlier work before inviting someone to take a task. Link related issues, agree on one observable outcome and welcome a result that disproves the proposed change. 查重后再认领，先约定一项能观察的结果。反例同样有价值。
3. For a video correction, compare the timecode with the [script](film_check.py) and the actual inputs. Distinguish changing a caption, changing evidence and proposing a new experiment. 视频问题请先用时间点核对脚本和原始数据，再判断应修字幕、核对证据还是新增实验。

## Review · 合入前

- Verify each author's [CLA statement](../CONTRIBUTING.md#pull-requests) for the submitted revision. Keep a private record of the PR, account, comment permalink, confirmed SHA, agreement version and authority check. Reconfirm new material. Discussions and reports alone need no CLA. 逐人核实合入授权和提交版本，记录留在私下。仅讨论与报告无需 CLA。
- Check paths, notices and provenance for code, models, AI assistance and third-party assets. Do not merge a generated model slice, process file, private log or unreviewed binary. 核实许可、素材来源和 AI 辅助范围。不要合入模型切片、工艺文件、个人日志或未经审查的二进制文件。
- Read workflow changes before running them. Keep fork checks read-only, without secrets, on hosted runners. Avoid executing a contribution on a machine holding private design data. Run the [offline checks](../CONTRIBUTING.md#offline-checks) and review changes to archived results separately. 先检查工作流，再在无密钥的托管环境验证。存档证据的变动要单独审查。
- Compare like workloads, process corners and routing budgets. Record regressions as well as gains. Ask for a small failing test for behavior changes and rerun the relevant checks on the reviewed commit. 匹配负载、工艺角和迭代预算。报告退步项，行为变更附最小回归用例，核对最终提交。

## Before tagging · 打标签之前

Start with a new checkout and an extracted source archive. Compare file lists, validate license texts, reproduce the [documented commands](RELEASE.md) and explain skips. Inspect all intended branches, tags and the history they expose. Review every separately distributed asset and check its checksum. Never bundle the local build directory. Link the exact revision and CI result in the notes. A passing report checks the archived experiment only.

使用全新检出和解压后的源码副本，比对清单、许可原文、入门命令及跳过项。检查要发布的各分支、标签和可见历史。独立核对媒体和其他附件。切勿打包本地构建目录。版本说明中给出准确提交与 CI 记录。报告通过只代表存档证据通过检查。
