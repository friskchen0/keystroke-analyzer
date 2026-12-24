# Keystroke Analyzer

> **接手前先读：** [`docs/STATUS.md`](docs/STATUS.md) 是跨机器、跨聊天的当前状态入口；协作规则见 [`AGENTS.md`](AGENTS.md)。开始任何任务前先读这两份文件。

面向 Windows 10/11 的本地键盘输入观察工具。目标是用系统可见的键盘事件做客观统计；不评价操作水平，不把输入事件等同于物理动作，也不根据输入事件断言游戏角色是否完成急停。

**当前 `main` 状态：仅有 P0 离线核心。** P1 源码已实现，审查修正已完成；Windows 实机验收待进行。P1 在 `feat/p1-windows-input` 分支（Draft PR [#2](https://github.com/friskchen0/keystroke-analyzer/pull/2)），尚未合并；详见 [`docs/STATUS.md`](docs/STATUS.md)。本地存储、JSON/CSV 导出、Python 打包和可用的录制 EXE 仍未实现。Windows 10/11 与 ATK RS6 的实机验证尚未执行。

## 当前能力

- 平台无关的核心事件模型：整数相对纳秒、序号、会话段、会话内匿名设备 ID、扫描码/扩展标识、make/break 和派生分类。
- 默认 WASD 白名单入口；未选定键在入口被丢弃，不保留事件或计数。
- 按设备与按键隔离的状态机：未知来源、重复 make、孤立 break、暂停/恢复/结束/设备移除的截断边界。
- 统计：raw make、observed down、重复/未知来源/孤立 break、完整与截断计数、完整按住时长、相邻按下间隔、A/D 与 W/S 正长度重叠、有向切换及正负零分布、会话总时长/有效时长。
- 控制边界以独立 `ControlRecord` 保留，并可通过 `Session.replay` 重建会话；边界不会被伪装成键盘释放事件。
- 核心仅使用 Python 标准库，无第三方运行时依赖。

当前 `main` 的 P0 Linux 验证结果：CPython 3.14.4 下 38 项 `unittest` 全部通过，测试完全离线，不向 OS 注入输入。完整日志见 [`reports/logs/P0-unittest.log`](reports/logs/P0-unittest.log)。P1 分支的 89 项离线测试与 Windows unrun 状态见 [`docs/STATUS.md`](docs/STATUS.md)。

## 运行测试

```bash
python3 -m unittest discover -s tests -t . -v
```

代码使用 Python 3.11+ 标准库特性，但当前只在 CPython 3.14.4 上验证。项目还没有打包配置；Windows 上使用哪个 Python/Tk/PyInstaller 版本将在后续任务中固定并验证。

## 当前 `main` 尚未包含

P1 分支 `feat/p1-windows-input` 已包含 Windows Raw Input 和最小诊断界面，但尚未合并、Windows 实机 unrun；`main` 当前仍不包含：

- Windows Raw Input 采集、真实时钟接入与 Windows 设备/扫描码映射（P1 分支已实现，未合并）；
- P1 最小诊断界面与开始/暂停/恢复/结束流程（P1 分支已实现，未合并）；
- 本地历史、原始事件/报告存储、JSON/CSV 导出与删除；
- 完整历史/统计 UI、Windows 11/10 实机测试、ATK RS6 验证、PyInstaller x64 打包与 EXE；
- 性能/资源测量。

Linux 上不能用常规 PyInstaller 直接生成 Windows EXE。当前没有 Windows 运行结果、可用录制 EXE 或游戏/反作弊兼容性结论。

## 使用边界

- 程序只陈述系统可见事件；不把输入事件当作物理按键动作，不推断游戏是否消费输入。
- 不实现输入注入、宏、自动急停/开枪、游戏内存访问、游戏注入或反作弊绕过。
- 不实现鼠标、键盘键程/磁轴深度、时间轴、录像同步或操作评分。
- 当前 `main` 的 P0 只使用离线测试事件，不接收真实键盘数据，不上传数据。

## 文档

- [协作规则（AGENTS.md）](AGENTS.md)
- [当前状态（接手前先读）](docs/STATUS.md)
- [技术决策与实施计划](docs/PLAN.md)
- [开发与测试说明](docs/DEVELOPMENT.md)
- [Windows 实机验收计划](docs/WINDOWS_TEST_PLAN.md)
- [路线图](ROADMAP.md)
- [P0 实现报告](reports/P0.md)

## 许可证与第三方组件

本项目以 [MIT License](LICENSE) 授权，版权人为 `friskchen0`。

当前 P0 仅使用 Python 标准库，不包含第三方代码或第三方资源。未来引入任何第三方组件或打包工具时，会在发行材料中补充其许可与通知。
