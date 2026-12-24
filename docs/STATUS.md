# Keystroke Analyzer — 当前状态

**更新时间：2026-12-24。**  
本文件是跨机器、跨聊天的当前状态入口。开始任何任务前先读本文件；协作规则见仓库根目录 [`AGENTS.md`](../AGENTS.md)。本文件目前位于未合并的 `docs/github-workflow` 分支，文档 PR 合并后进入 `main`。

## 当前阶段与任务

| 项目 | 当前状态 |
|---|---|
| 项目阶段 | P0 公开基线保留在 `main`；P1 代码在功能分支；Windows 实机尚未验收 |
| P1 任务 | Windows Raw Input 采集与最小诊断界面：**P1 源码已实现，审查修正已完成；Windows 实机验收待进行。** |
| 工作流任务 | 建立 `AGENTS.md`、README 协作入口和本状态文件；文档 PR 待审查/合并 |
| 最新已验证代码 | `d6000b98219588a3815ee1fa9ecb1a310157aa98`（`feat/p1-windows-input`） |
| 最终提交口径 | 以各 PR 的最新 HEAD 为准；本文件不写入“自身最终提交哈希” |

关联条目：

- P1 Issue：[#1](https://github.com/friskchen0/keystroke-analyzer/issues/1)
- P1 Draft PR：[#2](https://github.com/friskchen0/keystroke-analyzer/pull/2)，分支 `feat/p1-windows-input`
- 流程文档 Issue：[#3](https://github.com/friskchen0/keystroke-analyzer/issues/3)
- 流程文档 PR：[#4](https://github.com/friskchen0/keystroke-analyzer/pull/4)，分支 `docs/github-workflow`

## 分支与当前状态

| 分支 | 当前内容 | 是否已推送 | 合并状态 |
|---|---|---|---|
| `main` | P0 公开基线 `b0b08b95ce07771ca4676afbc64ba319125a3b5a` | 是 | 不变 |
| `feat/p1-windows-input` | P1 提交 `d6000b9…`、审查修正、测试和阶段报告 | 是 | Draft PR #2，未合并 |
| `docs/github-workflow` | 本文件、`AGENTS.md`、README 协作入口 | 是 | 文档 PR 待审查/合并 |

`main` **不包含 P1**。流程文档合并前，`main` 也还没有 `AGENTS.md`/`docs/STATUS.md` 的已合并版本。Windows 接手不能默认使用 `main`。

## 已完成

- P1 Raw Input 适配、白名单过滤、E0/E1 身份表、队列/单消费者线程、暂停确认、设备移除、锁屏/休眠自动暂停、错误处理、P0 集成和最小诊断界面已提交到 `feat/p1-windows-input`。
- P1 Issue #1、分支推送和 Draft PR #2 已建立。
- Linux 离线验证：CPython 3.14.4，**89 项测试通过**（P0 原有 38 项 + P1 新增 51 项）。
- 测试依据提交：`d6000b98219588a3815ee1fa9ecb1a310157aa98`。最终代码以 P1 PR 最新 HEAD 为准。
- 测试命令：

  ```bash
  python3 -m unittest discover -s tests -t . -v
  ```

- 证据文件（均在 `feat/p1-windows-input` 分支）：
  - `reports/P1.md`
  - `reports/logs/P1-unittest.log`
  - `reports/logs/P1-environment.txt`
  - `reports/logs/P0-unittest.log`
- P0 原有测试保留；P1 的 README 产品定位、P1 报告、Windows 11 接手步骤和手动清单在该分支。
- 审查修正已完成：`WM_INPUT` 的 `RIM_INPUT` 路径按微软要求恰好清理一次（正常/过滤/异常；`RIM_INPUTSINK` 不清理、清理失败不重试）；`SessionProcessor.event_count` 使用 O(1) 计数；非 Windows 启动拒绝测试在 `win32` 上 skip，真实 Windows 验收仍为手工清单。
- 流程文档分支已写入 `AGENTS.md`、`docs/STATUS.md` 和 README 协作入口。

## 未完成与阻塞

- **P1 Windows 实机验收未完成（unrun）**：Raw Input 注册和消息循环、真实键盘扫描码/时钟、WTS 锁屏、电源休眠、设备拔插、tkinter 窗口、线程退出和注册失败显示均未运行。
- P1 Issue #1 保持未完成；PR #2 保持 **Draft**，不得提前合并或关闭 Issue。
- P1 PR 当前没有包含 `AGENTS.md`/`docs/STATUS.md`；流程文档 PR 合并后，P1 分支需要 rebase 到新的 `main`，并处理 README 等文档的合并冲突。该操作不改变 P1 行为。
- 流程文档 PR #4 待审查/合并；本分支尚未合并，合并前 `main` 没有 `AGENTS.md`/`docs/STATUS.md` 的已合并版本。
- Windows 10、ATK RS6、游戏环境、PyInstaller/EXE 和性能测量未验证；无法验证的继续保持 `unrun`。
- P2 存储/历史/导出、P3 完整界面、P4 打包、P5 更广实机验证尚未开始。

## 已验证的平台与结果

| 平台/检查 | 结果 | 证据 |
|---|---|---|
| Linux x86_64，CPython 3.14.4，P1 离线测试 | passed：89/89 | `feat/p1-windows-input` 的测试日志 |
| P0 既有测试 | passed：38/38，未删改 | `reports/logs/P0-unittest.log` |
| Windows 11/10 源码运行与真实输入采集 | unrun | 无 Windows 结果 |
| Windows Raw Input、WTS、电源、设备拔插 | unrun | 无 Windows 结果 |
| Windows tkinter 窗口/DPI/交互 | unrun | 无 Windows 结果 |
| Windows EXE/PyInstaller/性能 | unrun | 未实现/未测量 |
| 游戏/反作弊环境 | unrun（本阶段不要求） | 无结论 |

Linux 测试使用合成的 `RAWINPUT` 字节、离线消息分派和确定性的队列/时钟；不能写成 Windows 输入采集、ATK RS6 或游戏环境通过。

## 下一步

| 负责人 | 动作 |
|---|---|
| DeepSeek | 已推送 P1 审查修正，继续使用 `feat/p1-windows-input` / Draft PR #2；处理审查意见时继续同一分支/PR；文档合并后按需 rebase P1 分支 |
| Codex | 审查 P1 Draft PR #2 的代码/测试证据/范围；审查流程文档 PR 的规则、README 入口和 STATUS 可接手性 |
| 用户 | 决定流程文档 PR 是否合并；安排 Windows 11 实机验证；确认 P1 结果后决定 P1 是否合并/发布 |
| Windows 接手者 | 按下方步骤测试 P1，把 edition/build、Python、键盘、时间和 P1-01 至 P1-11 结果提供给用户/实现方 |

DeepSeek 和 Codex 不自行合并 PR、不启用自动合并、不发布 Release。

## Windows 接手

**代码分支：** `feat/p1-windows-input`（P1 Draft PR #2）。  
**当前状态/规则：** `docs/github-workflow`（流程文档 PR；合并后改看 `main` 的 `AGENTS.md` 和 `docs/STATUS.md`）。  
**不要把 `main` 当作包含 P1 的分支。**

在 Windows 11 仓库根目录：

```powershell
py -3.14 -m keystroke_analyzer.platform.windows.app --keys W,A,S,D
```

- 先读 `feat/p1-windows-input:reports/P1.md` 的 Windows 11 步骤和 P1-01 至 P1-11 手动清单。
- 默认白名单为 `W,A,S,D`；运行前确认测试环境，优先使用中性文本，不在聊天/密码输入框测试。
- 记录 Windows edition/build、CPython 版本、键盘型号/布局、连接方式、测试时间、实际结果和未运行项。
- 把结果提供给用户/实现方；实现方按证据更新 Issue #1、PR #2 和本文件。未执行或无法确认的项目保持 `unrun`。
- 不要求为了流程文档任务执行 Windows 测试；但 P1 的 Windows 验收完成前，Issue #1 不关闭、PR #2 保持 Draft。

## README / ROADMAP / 阶段报告核对

- `feat/p1-windows-input`：README 已更新产品定位、P1 状态、Windows 步骤；ROADMAP 标记 P1 代码实现与 Windows unrun；`reports/P1.md` 提供实现/测试/未运行证据。
- `main`：仍是 P0 公开基线；当前不声称 P1 已合并。
- `docs/github-workflow`：只增加协作规则、README 入口和当前状态入口；不改 P1 行为，不机械重复 P1 报告或伪造 Windows 结果。流程文档合并后再按实际合并顺序更新 P1 分支和本文件。
