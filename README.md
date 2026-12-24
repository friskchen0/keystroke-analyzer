# Keystroke Analyzer

Keystroke Analyzer 是面向 FPS 玩家、尤其 VALORANT 玩家的本地键盘输入观察与分析工具。当前重点是 **WASD、反向键重叠、方向切换及连续横移的时序**。

它只报告系统可见的键盘事件及由这些事件计算出的时序事实：**不评价玩家操作水平，不把输入事件等同于物理按键动作，不推断游戏角色是否完成急停，也不推断游戏是否消费了输入。** 项目与 Riot Games、VALORANT 没有关联，也未获其认可或授权；名称仅用于说明目标用户和观察场景。当前使用临时名称 Keystroke Analyzer。目标平台为 Windows 10/11；当前源码运行与验证计划以 Windows 11 为主，Windows 10 尚未验证。

**当前状态：P1 源码已实现，审查修正已完成；Windows 实机验收待进行。** P0 离线核心、P1 Windows Raw Input 适配和最小诊断界面已在仓库中。Windows 11 上的 Raw Input 注册、后台接收、真实键盘、锁屏/休眠、设备拔插、tkinter 窗口与实际时钟行为均未实机验证（unrun）；Linux 上验证的只是离线逻辑。本地存储、历史、JSON/CSV 导出、PyInstaller/EXE 和性能数据尚未实现。

## 当前能力

### P0 离线核心（Linux 已验证）

- 平台无关的事件模型：整数相对纳秒、序号、会话段、会话内匿名设备 ID、扫描码、`extended`、精确的 `e0`/`e1` 标识、make/break 和派生分类。
- 默认 WASD 白名单；未选定键在核心入口丢弃，不保留事件、设备、时间或计数。
- 按设备与按键隔离的状态机：未知来源、重复 make、孤立 break、暂停/恢复/结束/设备移除的截断边界。
- 统计：raw make、observed down、重复/未知来源/孤立 break、完整与截断计数、完整按住时长、相邻按下间隔、A/D 与 W/S 正长度重叠、有向切换及正负零分布、会话总时长/有效时长。
- 控制边界以独立 `ControlRecord` 保留，并可通过 `Session.replay` 重建会话；边界不会被伪装成键盘释放事件。

### P1 Windows Raw Input 与最小诊断界面（代码已实现，Windows unrun）

- 使用 `ctypes` 注册键盘 Raw Input（TLC usage page `0x01` / usage `0x06`），以 `RIDEV_INPUTSINK | RIDEV_DEVNOTIFY` 在后台接收；注册的是键盘类，不是单个键。
- 独立消息线程拥有隐藏的顶层窗口和 Raw Input 消息循环；控制流转由单独的单消费者线程处理，tkinter 只在主线程轮询状态。**界面打开时默认停止，点击“开始”前不记录。**
- 白名单默认 `A/D/S/W`，可用 `--keys` 指定；只把白名单中的、具有精确扫描码/E0/E1 身份的键送入队列。非选定键不转换为文本、不分配设备/序号、不入队、不写入日志。Windows 本身仍会向进程投递键盘类消息；本工具承诺的是不保留、不解析文本、不导出。
- `time.perf_counter_ns` 在 `WM_INPUT` 接收入口取样，再转换为相对会话开始的整数纳秒；保留事件序号、扫描码、`extended` 以及独立 `e0`/`e1`、匿名设备来源。相同接收刻度由序号决定处理顺序，不推断物理同时或游戏内响应。
- 明确的按键身份表：E0 的 Ctrl/Alt/Enter/方向与导航键和未扩展的同扫描码键分开；E1 Pause 序列以及 Print Screen、Num Lock、Scroll Lock 等特殊/歧义键在 P1 中不支持，直接丢弃，不会误映射到其他键。
- 有界输入/控制队列；溢出、注册失败、消息线程异常、处理线程异常和异常 Raw Input 包都会转为显式错误，界面不再显示正常记录。
- `WM_WTSSESSION_CHANGE` 的锁屏和 `WM_POWERBROADCAST` 的休眠会请求自动暂停；解锁/唤醒不会自动恢复。`WM_INPUT_DEVICE_CHANGE` 的设备移除会建立 P0 设备移除边界，并以匿名设备 ID 隔离状态。
- 最小诊断界面只有“开始、暂停、恢复、结束”四个命令，加状态/错误显示和一段只读的单次会话摘要。没有历史、导出、白名单文本输入或聊天/密码语境识别。
- 真实事件由 `SessionProcessor` 送入既有 P0 `Session`，复用重复 make、截断、设备移除和可重放控制边界。P1 不保存磁盘数据；关闭窗口会停止采集线程并结束当前内存会话。
- 所有 Windows API 对象延迟到 Windows 消息线程中加载；Linux 上导入模块不会加载 `user32`/`wtsapi32`。
- 审查修正：`WM_INPUT` 的 `RIM_INPUT` 路径在正常、过滤和异常情况下都按微软要求调用 `DefWindowProc` 清理且恰好一次，`RIM_INPUTSINK` 不走该清理，清理失败不重试；`SessionProcessor.event_count` 使用常数时间计数；平台拒绝测试在 `win32` 上跳过，真实 Windows 验证仍是手工清单。

**P1 不是 Windows 实机通过。** Raw Input 注册、WTS/电源广播、真实设备消息、tkinter 窗口和 Windows 时钟表现全部是 unrun；具体未运行项见 [P1 实现报告](reports/P1.md)。

## 验证状态

- Linux 本地验证：CPython 3.14.4，**89 项 `unittest` 全部通过**（P0 原有 38 项 + P1 离线 51 项）。
- P1 测试只使用离线合成的 `RAWINPUT` 字节、消息分派逻辑、确定性时钟和内存事件；**不调用 Windows API、不打开真实键盘、不注入 OS 输入**。平台拒绝用例在 `win32` 上 skip；测试套件不会启动真实 Raw Input。
- 完整日志：[`reports/logs/P1-unittest.log`](reports/logs/P1-unittest.log)；环境记录：[`reports/logs/P1-environment.txt`](reports/logs/P1-environment.txt)。P0 原始日志保留在 [`reports/logs/P0-unittest.log`](reports/logs/P0-unittest.log)。
- 当前没有 Windows 11/10 运行结果、ATK RS6 结果、实际锁屏/休眠/拔插证据、可用录制 EXE 或打包结果，也没有游戏/反作弊兼容性结论。

运行测试：

```bash
python3 -m unittest discover -s tests -t . -v
```

代码使用 Python 3.11+ 标准库特性；当前只在 CPython 3.14.4 Linux 上验证，未对其他 Python 版本、Windows Python 或 Tk 版本作兼容声明。

## Windows 11 源码运行步骤（尚未实机执行）

1. 准备 Windows 11 x64 和 CPython 3.14.4（x64，官方安装包包含 Tk）。建议使用与 Linux 验证一致的 Python 版本；不安装第三方包，不需要管理员权限。
2. 在仓库根目录打开 PowerShell，运行：

   ```powershell
   py -3.14 -m keystroke_analyzer.platform.windows.app --keys W,A,S,D
   ```

   如果系统没有 `py` 启动器，改用对应的 `python -m ...`。默认白名单为 `W,A,S,D`。
3. 窗口打开后应显示“已停止（默认不记录）”。启动时若 Raw Input/WTS 注册失败，状态区显示错误且“开始”禁用。
4. 点击“开始”后测试；锁屏、休眠会自动暂停且不会自动恢复。按 [P1 实现报告](reports/P1.md) 的手动清单逐项记录结果。Windows 上尚未执行这套步骤。
5. 切换到聊天、浏览器、密码输入或其他敏感输入前，请先暂停或退出。白名单仍可能包含聊天中会出现的字母；本工具不识别语境。

## 尚未实现或验证

- Windows 11/10 实机验证：后台接收、锁屏/休眠、设备拔插、注册失败的实际显示、tkinter 窗口和真实时钟；
- 本地历史、原始事件/报告存储、JSON/CSV 导出与删除；
- 完整历史/统计界面（P1 只有最小诊断摘要）；
- Windows 打包、固定运行时、PyInstaller 和 EXE；
- 性能/CPU/内存测量；
- 鼠标、键程/磁轴深度、时间轴、录像同步、多会话比较；
- 游戏进程集成、游戏兼容性结论、反作弊相关结论。

## 使用边界

- 程序只陈述系统可见事实；不把输入事件当作物理按键动作，不推断游戏是否消费输入，也不判断游戏角色是否完成急停。
- 不实现输入注入、宏、自动急停/开枪、游戏内存访问、游戏注入或反作弊绕过。
- 不实现鼠标、键盘键程/磁轴深度、时间轴、录像同步或操作评分。
- P1 后台采集是明确功能；在聊天、浏览器或密码输入前暂停。白名单不是隐私过滤器。
- P1 不上传数据，不写会话文件；关闭窗口会丢弃内存摘要。

## 文档

- [技术决策与实施计划](docs/PLAN.md)
- [开发与测试说明](docs/DEVELOPMENT.md)
- [Windows 实机验收计划](docs/WINDOWS_TEST_PLAN.md)
- [路线图](ROADMAP.md)
- [P1 实现报告](reports/P1.md)
- [P0 实现报告（历史）](reports/P0.md)

## 许可证与第三方组件

本项目以 [MIT License](LICENSE) 授权，版权人为 `friskchen0`。当前代码使用 CPython 标准库（包括 `ctypes` 和 `tkinter`）与 Windows 系统 API，没有新增第三方 Python 包、`requirements.txt` 或二进制依赖。`tkinter` 依赖的 Tcl/Tk 由所使用的 CPython 安装提供，仓库不捆绑它们；未来打包发行时需要在发行材料中核对并附带相应许可通知。
