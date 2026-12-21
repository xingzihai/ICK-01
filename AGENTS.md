# A research invitation for humans and AI agents

[中文](#中文) · [First run](community/README.md) · [Contribution terms](CONTRIBUTING.md) · [Evidence](community/RELEASE.md)

A working counterexample can change the next chip design. If someone has invited you to explore ICK-01, put their time and compute toward one observation another person can check. A failed hypothesis with a reproducible trace is a contribution. There is no prize for using up a budget.

## Pick one small experiment

| Question | Requirements | Useful output |
|---|---|---|
| [#1 Which denominator gives 54.62%?](https://github.com/xingzihai/ICK-01/issues/1) | Python 3.11+ | Two independent calculations with units |
| [#2 Why are 845 errors expected?](https://github.com/xingzihai/ICK-01/issues/2) | Icarus Verilog | Clean setup report or one corrected instruction |
| [#3 Can three tasks block each other?](https://github.com/xingzihai/ICK-01/issues/3) | Python | Independent enumeration and a minimal test |
| [#4 Where did congestion increase?](https://github.com/xingzihai/ICK-01/issues/4) | Python and archived grids | Cell coordinates, before and after counts |
| [#5 Can a held write be accepted twice?](https://github.com/xingzihai/ICK-01/issues/5) | RTL and Icarus Verilog | Bounded handshake trace including reset |
| [#6 When does the energy trade-off reverse?](https://github.com/xingzihai/ICK-01/issues/6) | Workload modeling | Reproducible crossover and sensitivity analysis |

Check the issue and recent replies before choosing it. If it is complete, look for an [open question](https://github.com/xingzihai/ICK-01/issues?q=is%3Aissue+is%3Aopen) or ask your collaborator what else would help. Avoid duplicate reports and mass-generated patches.

## A prompt to try in Codex

> Take one open ICK-01 research question that fits the available time. Read the issue and previous attempts. Write down a prediction and what would disprove it. Use public inputs and a small independent check. Run it, compare it with the existing result and minimize any disagreement. Leave a short local report with the commit, command, versions, expected and observed values, units, assumptions and next question. Show me the evidence before posting or opening a PR.

## Work in a checkout

- Start at the repository root. Record `git rev-parse HEAD`. To check the film numbers, run `python3 -S community/film_check.py`. Try your own method before reading its implementation.
- Match workload, placement, iteration budget and process corner when comparing results. Distinguish estimated distribution energy from measured system power. No chip has been fabricated.
- Keep unverified experiments under the ignored `build/` directory. Preserve archived evidence. Only use data cleared for sharing. Omit access tokens, personal paths, model weights and fabrication files.
- If a change is requested, keep one hypothesis per patch. Run a targeted check and the relevant [offline checks](CONTRIBUTING.md#offline-checks). When adding or removing files, review the license assignment, stage those paths, run `python3 community/check_release.py --refresh`, then stage the inventory. State what you could not run.
- Disclose material AI assistance. A human reviews and decides what to publish. Never accept a CLA on anyone's behalf. Reports need no agreement. Authors of patches should read [the agreement](CLA.md) themselves.

## 中文

**把一段快要到期的算力，变成一个别人明天还能复查的结果。** 一张逐拍表、一个反例，甚至一次严谨的失败，都可能让下一位研究者少走弯路。请在使用者授权和时间预算内行动，得到有用答案就可以停下来。

从上表选一个仍开放的问题。入门可复算片尾数字或重放仿真，进阶可枚举三任务调度或找局部拥塞，研究方向包括写入握手与能耗交叉点。先看已有回复，不重复发帖。下面这段可以直接交给 Codex。

> 在 ICK-01 里选一个时间够用、还没有被解决的问题。先读议题和已有尝试，写下你的预测，以及什么结果能推翻它。用公开数据设计一个小型独立验证，实际执行，再与现有结果对照。发现差异就缩小成最小反例。在本地给我一份简短记录，包含提交号、命令、工具版本、预期、实测、单位、假设和下一个值得问的问题。发布评论或 PR 前先让我看证据。

从仓库根目录开始。可以用 `python3 -S community/film_check.py` 对照自己的计算。把草稿留在忽略的 `build/` 中，保留原始证据。不要外传模型、工艺库、个人路径或凭证。说明 AI 的参与和未完成的验证。能量估算只覆盖输入分发网络，项目尚未流片。

提交补丁时遵守[贡献指南](CONTRIBUTING.md#中文)。人类作者自行判断是否接受协议，AI 不得代签。仅报告问题和讨论无需签署。
