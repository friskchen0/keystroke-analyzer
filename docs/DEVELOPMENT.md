# 开发与测试说明（P0 + P1）

## 当前范围与状态

仓库包含 P0 离线核心，以及 P1 的 Windows Raw Input 适配、处理线程和最小诊断界面。**P1 源码已实现，审查修正已完成；Windows 实机验收待进行。** P1 在 Windows 上的实际行为全部未运行（unrun）：Raw Input 注册、隐藏窗口、WTS 锁屏/电源休眠消息、真实设备移除、真实键盘时间戳、tkinter 窗口和 Windows 线程退出都没有实机结果。Linux 上只验证了离线解析、身份表、确定性队列/线程和 UI 状态函数。本地存储、历史、JSON/CSV 导出、PyInstaller 和 EXE 仍未实现。

- 运行环境（本地验证）：Linux x86_64，CPython 3.14.4，`unittest` 标准库。
- 代码使用 `enum.StrEnum` 等 Python 3.11+ 特性，但当前只在 CPython 3.14.4 上运行过测试；未对其他 Python 版本、Windows Python 或 Tk 版本作兼容声明。Windows 运行时版本仍需实机验证后固定。
- 无第三方 Python 依赖，无 `requirements.txt`；未安装系统包。P1 使用标准库 `ctypes`、`tkinter` 和 Windows 系统 API。
- `tkinter` 可以导入（Tk 8.6），但 P1 窗口没有实际显示运行；`pytest` 和 PyInstaller 未安装。Windows API 对象只在 Windows 消息线程启动时加载；Linux 导入模块不会构造 `WinDLL`。
- 当前目录包含 `platform/windows` 和 `ui`；不包含 C++、数据库、插件系统、Web 服务或存储层。

## 测试

在项目根目录执行：

```bash
python3 -m unittest discover -s tests -t . -v
```

最近一次完整日志：`reports/logs/P1-unittest.log`（89 项：P0 原有 38 项 + P1 51 项离线测试）；环境检查日志：`reports/logs/P1-environment.txt`。P0 原始日志保留在 `reports/logs/P0-unittest.log`。测试完全离线，使用内存中的确定性事件、合成的 `RAWINPUT` 字节、消息分派逻辑和整数纳秒时间戳；不调用 Windows API、不发送 SendInput、不打开真实设备、不注入 OS 输入。

可选的字节码编译检查（会生成被 `.gitignore` 忽略的 `__pycache__`）：

```bash
python3 -m compileall -q keystroke_analyzer tests
```

## 目录结构

```text
keystroke_analyzer/
  __init__.py
  core/
    __init__.py      公共导出
    errors.py        输入/状态错误
    models.py        事件、分类、边界、持有与控制边界记录的数据结构
    session.py       会话状态机、边界处理和统计累积
    stats.py         不可变报告与 DurationStats
  platform/windows/
    __init__.py
    keymap.py        显式扫描码 / E0 / E1 身份表和白名单校验
    raw_input.py     RAWINPUT 解析、ctypes 消息线程和设备匿名 ID
    records.py       P1 传输记录
    pipeline.py      有界队列、处理器线程、P0 适配和控制状态
    app.py           Windows 源码入口与启动错误接线
  ui/
    __init__.py
    diagnostic.py    四命令最小诊断窗口与只读摘要
tests/
  support.py         确定性事件脚本（只供测试）
  test_required_samples.py
  test_classification_and_boundaries.py
  test_input_contract.py
  test_statistics.py
  test_replay.py
  test_imports.py
  test_windows_keymap.py
  test_windows_rawinput.py
  test_windows_pipeline.py
  test_diagnostic_ui.py
reports/
  P0.md
  P1.md
  logs/
docs/
  DEVELOPMENT.md
```

`storage` 目录仍留待 P2。

## 核心输入契约

`KeyInput` 字段为：`seq`、`t_rel_ns`、`device_id`、`scan_code`、`extended`、`key`、`action`，以及可选末尾字段 `e0`、`e1`（默认 `False`）。`Action` 只有 `MAKE`/`BREAK`。核心输出 `CoreEvent` 另带 `segment_id` 和派生 `classification`，同样保留 `e0`/`e1`。`extended` 保持兼容，表示组合扩展标志；P1 适配器事件中它等于 `e0 or e1`。P0 核心不校验扫描码到按键的 Windows 映射；P1 在 `keymap.py` 中完成映射。状态隔离键是 `(device_id, key)`。

- **白名单最先生效**：未选定键在入口直接丢弃，不保留事件、设备、时间或计数；其 `seq`/时间也不会推进核心时钟。日志/导出不保留这些键。
- **只有 recording 中、已选键、且通过顺序校验的事件**会保留并改变状态。
- 已选键在 paused 中到达时直接丢弃，不改变状态或时钟；这是暂停内释放不建立基线、不拼接的实现方式。
- 已选键在 start 前或 end 后到达会抛出 `SessionStateError`。未选定键仍按白名单规则先丢弃。
- `seq` 必须在已保留事件中严格递增；相同 `t_rel_ns` 的事件按递增 `seq` 处理。边界时间也不得回退。倒序时间抛出 `NonMonotonicTimeError`；重复/倒退序号抛出 `NonIncreasingSequenceError`。核心**不会重排**倒序输入；调用方必须按序号提供事件。
- `t_rel_ns` 是相对会话开始的整数纳秒；`start()` 将起点定为 0。UTC 标签只经 `start(utc_label=...)` 保存在报告元数据中，不参与解析、排序或计算。
- 生命周期为 `start -> recording -> pause -> paused -> resume -> recording -> end`；允许在 paused 上直接 `end`。设备移除只在该设备的 recording 状态下处理。

### 派生分类

| 输入情况 | 分类 | 计数/状态 |
|---|---|---|
| make，键状态 UNKNOWN | `unknown_origin` | 新增 down 计数但不属于已知来源 down；建立未知来源持有 |
| make，键状态 RELEASED | `observed_down` | 新增已知来源 down；开始完整/截断候选 |
| make，键已 down | `repeated_make` | 不新增 down、不重置起点 |
| break，键已 down | `observed_up` | 关闭持有；只有来源已知且 break 观察到的持有进入完整时长 |
| break，键未 down | `orphan_break` | 显式计数；UNKNOWN 时据此建立已释放基线 |

初始基线事件本身是 break，因此计入 `orphan_break`。在 sample 测试中，每个基线键会产生一个 orphan break；测试对此有断言。

## 边界与报告口径

- 暂停、结束或设备移除时，仍按下的持有被关闭为 `HoldRecord`，`censor_reason` 为 `pause`/`end`/`device_removed`，`ended_ns` 是边界时间而不是真实 up。不会生成 `CoreEvent` 的 break。
- start、pause、resume、end、device_removed 也会以元数据记录的形式保留为 `ControlRecord`（`session.control_records`），与键盘事件分开；不把控制边界伪装成 up。
- 暂停/恢复后状态全部重置为 UNKNOWN，开始新的 `segment_id`；设备移除只重置该设备，会话段继续。
- 报告的 `total_duration_ns` 是从会话开始到最后一个已保留时间戳/边界的经过时间（包含暂停与空闲）；`effective_duration_ns` 是所有 recording 段时长之和。报告快照若在 recording 中生成，当前未关闭的持有尚未进入 complete/censored；最终报告应在 pause 或 end 后生成。
- 完整持有仅包括来源已知且由观察到的 break 关闭的持有。未知来源闭合持有单独计入 `unknown_origin_closed_count`；截断持有进入 `censored_count`，并区分已知/未知来源。
- `raw_make_count = observed_down_count + unknown_origin_count + repeated_make_count`。在闭合计数的最终报告中，`observed_down_count = complete_hold_count + censored_known_origin_count`，`unknown_origin_count = unknown_origin_closed_count + censored_unknown_origin_count`。
- 空统计的 `count` 为 0、空和 `total_ns` 为 0，`mean_ns`/`median_ns`/`min_ns`/`max_ns` 为 `None`。不使用 0 或 NaN 冒充均值。均值和偶数中位数用 `fractions.Fraction` 精确保存，时间/差值本身始终是整数纳秒。
- 相邻 down 间隔只取同设备、同有效段内相邻的 `observed_down`（非重复、来源已知），按递增 `seq` 排序；重复 make、未知来源 make 不进入该序列，也不打断已过滤序列的相邻关系。边界和设备移除会清空上一个 down。跨键和有向键对分别统计，同键对单独列出。
- A/D、W/S 重叠按同设备、同段计算半开区间的正长度交集。主 `valid` 要求双方来源已知，且重叠的结束点是至少一方被观察到的 break；某个键后来才被边界截断，不会追溯排除此前已经完整观察到的重叠。`censored` 单列双方来源已知但重叠在边界处结束、没有观察到 break 的重叠；至少一方未知来源的重叠进入 `unknown_origin_excluded`，不混入主分布。
- 切换只使用双方都处于已知 released/down 状态的有效段/设备状态机。旧键释放后等待相反键 down；重叠时第二键先 down、旧键先 up 才完成。相反键先 up 只取消候选；旧键重新 down 取消已释放候选；暂停、结束、设备移除按边界取消候选。未知来源的按下不会形成已知来源切换，未知/挂起状态不延续有效切换，状态机在该方向对上暂停跟踪。每个 down 通过序号集合保证最多归属一次切换。完成切换后新键持有即使随后截断，已完成的切换仍保留，因为两个时间戳均来自已观察事件。Δ 分布独立记录正/负/零计数；零只表示同一时间刻度。
- 切换取消计数用于解释“未形成切换”的候选。P0 没有独立的“标记数据缺口为未知状态”入口，所以 `unknown_state` 取消计数在当前事件模型下预期为 0；暂停、结束、设备移除分别以 `boundary` 计数。报告中的 `censored_by_reason` 使三类截断可区分。

更详细的规则、样例与偏差说明见 `reports/P0.md`。

## 控制边界记录与重放

`ControlRecord` 字段为 `kind`、`t_rel_ns`、`after_seq`、`device_id`、`utc_label`：

- `kind` 为 `start`、`pause`、`resume`、`end`、`device_removed`。
- `after_seq` 是该控制操作之前最后一个已保留键盘事件的 `seq`；尚无已保留事件时为 `None`。记录列表顺序保留相邻控制操作之间的顺序。
- `start` 的 `t_rel_ns` 为 0，并可携带 `utc_label`；设备移除携带匿名 `device_id`。
- 控制记录不进入 `session.events`，因此设备移除、暂停、结束等边界不会产生伪造的 break。被截断的键盘持有仍以 `HoldRecord` 的 `censor_reason` 表示。

重放命令式接口：

```python
replayed = Session.replay(
    original.selected_keys,
    original.events,
    original.control_records,
)
```

- `events` 是已保留的事件（`CoreEvent` 或原始 `KeyInput`），按原顺序提供；`Session.replay` 会重新运行状态机和统计。未选定或被暂停丢弃的事件本来就不在记录中，不需要重放。
- 重放按 `after_seq` 把事件与控制边界交错还原：`after_seq is None` 的控制记录先应用，其余记录在对应事件之后应用。每个控制记录都必须被消费；引用不存在事件的记录会抛出 `InvalidInputError`。
- P0 的回归测试比较重放前后的 `events`、`control_records` 和完整 `report()` 相等，并检查被设备移除/暂停截断的持有确实被标记为 censored 而不是伪造 up。P0 未定义磁盘序列化格式；持久化仍归 P2。

## P1 Windows Raw Input 适配（代码已实现，Windows unrun）

实现位于 `keystroke_analyzer/platform/windows/` 与 `keystroke_analyzer/ui/diagnostic.py`。以下设计以 Windows 11 为目标，但所有 Win32 调用路径都尚未在 Windows 执行。

### 入口、身份和时钟

- Win32 键盘类注册使用 TLC usage page `0x01` / usage `0x06`，窗口消息目标为隐藏的顶层窗口。标志为 `RIDEV_INPUTSINK | RIDEV_DEVNOTIFY`；不使用 `RIDEV_NOLEGACY`，不拦截或改变其他应用的输入。窗口消息线程独立于 Tk 主线程。
- `WM_INPUT` 入口附近调用 `time.perf_counter_ns()` 取样；源事件携带绝对刻度和递增序号。处理器用控制命令的绝对时间戳为会话起点，转换为 P0 的整数相对纳秒 `t_rel_ns`。不把相同刻度推断为物理同时，也不推断游戏内响应。
- `WM_INPUT` 的 `RIM_INPUT` 路径在正常、过滤、异常处理结束后恰好调用一次 `DefWindowProcW` 清理；`RIM_INPUTSINK` 不走该清理；清理失败不重试。该行为用离线 fake 对象测试，真实 Windows 调用仍属手工验收。
- `keymap.py` 以 `(scan_code, e0, e1)` 三者查表。E0 的左右 Ctrl/Alt、主 Enter/Numpad Enter、方向/导航键与非扩展同扫描码键不能共用状态。E1 Pause 序列以及 Print Screen、Num Lock、Scroll Lock 等特殊/歧义键没有 P1 键表条目，直接丢弃；这不是 P0 的扫描码限制，而是适配层明确的支持边界。
- 支持的名字包括 A–Z、数字行、`ESC`、`TAB`、`BACKSPACE`、`SPACE`、`CAPSLOCK`、`ENTER`、`NUMPADENTER`、左右 Ctrl/Shift/Alt、方向键、`HOME`/`END`/`PAGEUP`/`PAGEDOWN`/`INSERT`/`DELETE` 和 F1–F12。未列入的名字在启动时拒绝。
- 白名单过滤发生在设备 ID 分配、序号推进和入队之前；未选定键不转换为文本、不写入日志、不进入 P0。Raw Input 注册的是键盘类，Windows 仍会把类别下的消息送到进程；这里承诺的是应用不保留、不导出、不解析为文本。
- 每个设备在会话内映射为不透明的 `dev-N`，不保存设备路径。`WM_INPUT_DEVICE_CHANGE` 的移除事件删除映射并发送设备移除控制；后续新设备分配新 ID，不会复用。
- `RI_KEY_BREAK` 决定 make/break；扫描码和 `e0`/`e1` 保存到 P0 事件。`0xFF` overrun 明确报错，不继续假装数据完整。

### 线程、队列和暂停语义

- 消息线程只做时间戳、白名单、身份/设备映射和入队；一个单消费者处理器线程独占 `Session`，处理器不直接访问 Tk。UI 用 `after` 轮询快照，不能代替采集或排序。
- 输入事件和控制命令共用一个有界 FIFO（默认容量 4096 事件 / 64 控制；可注入更小容量测试）。控制时间戳在队列锁内取样。输入/控制队列溢出都是可见错误，不做静默丢弃。
- 每个 UI 命令带确认令牌：开始、暂停、恢复、结束在处理器实际应用前保持 pending，按钮禁用。**暂停确认之后，排队在暂停边界之后的键盘事件被丢弃，不再进入 `Session`。** 开始/恢复边界还记录可接收门槛，捕获时刻早于边界的事件即使因线程调度晚入队也会被丢弃，避免与 P0 单调时间冲突。
- `SessionProcessor.event_count` 使用保留事件计数器（O(1)），不在输入热路径复制 `Session.events`；开始/新会话清零，暂停/恢复/结束保持，未保留事件不计数。
- 暂停/恢复/结束/设备移除都由 P0 状态机建立截断边界，不伪造 break。`Session.control_records` 保留这些边界，`Session.replay` 可在离线测试中重建并比较事件、控制和报告。
- 锁屏来自 `WM_WTSSESSION_CHANGE` 的 `WTS_SESSION_LOCK`，休眠来自 `WM_POWERBROADCAST` 的 `PBT_APMSUSPEND`；解锁和唤醒不产生恢复命令。用户仍需显式点击“恢复”。源线程异常或意外退出通过错误回调上报。
- 采集启动（Raw Input/WTS 注册）失败、源线程异常、处理线程异常、队列溢出都转为 UI 错误状态，禁用继续记录，不显示“记录中”。P1 没有磁盘存储，所以关闭窗口停止线程并结束内存会话，不声称保存成功。

### P0 集成与界面

- `SessionProcessor` 将每个 `CapturedKey` 转为带 `seq`、相对纳秒、扫描码、`extended`、`e0`/`e1`、匿名设备 ID 的 `KeyInput`，并原样调用 P0 的 `start`/`ingest`/`pause`/`resume`/`end`/`device_removed`。重复 make、截断、跨设备隔离、重叠和切换统计仍由 P0 负责。
- 最小诊断界面只有开始、暂停、恢复、结束四个按钮，加状态/错误、白名单/事件计数和一段只读的当前会话 P0 摘要（无历史、导出或输入框）。默认停止；白名单由命令行 `--keys` 固定，在会话有效期间不改变。
- P1 不实现存储、历史、游戏进程读取、游戏内存、注入、反作弊集成或游戏内结果判断。当前没有 Windows 结果，不能在文档中写作 Windows 通过。

## 测试组织

- `tests/support.py` 的 `SessionScript` 只用于测试，自动递增 `seq`，不接触 OS。
- 测试全部检查具体计数值、均值/中位数/最大值、Δ 符号、重叠、边界标记和错误类型，不只验证“没抛异常”。
- 固定 ms 样例先送入基线 up 事件，再整体加正偏移；断言的是时长、Δ、重叠与计数，而不是被偏移后的绝对时间。
- 新测试必须继续使用离线事件、合成 Raw Input 字节/消息分派和确定性时钟值；P1 的 Windows API 加载与注册路径不能靠 mock 计作 Windows 通过。平台拒绝用例在 `win32` 上 skip；不要添加会在 Windows 普通单元测试中启动真实 Raw Input 的用例。不要添加 SendInput、真实键盘、GUI/窗口创建或网络调用。

## 尚未实现或实机验证

- P1 的 Windows 11/10 实机部分：Raw Input 注册、隐藏窗口消息循环、后台接收、真实键盘扫描码/时钟、WTS 锁屏、电源休眠、设备移除、tkinter 窗口、线程退出和错误显示都未运行。`docs/WINDOWS_TEST_PLAN.md` 中尚未有实测项目通过。
- P2：会话元数据/原始事件/报告存储、历史、JSON/CSV 导出和删除。
- P3：完整历史/统计界面；P1 只有最小诊断。
- P4：Windows 运行时固定、PyInstaller、EXE、许可与发行材料。
- 性能/资源测量、鼠标、键盘键程/磁轴深度、时间轴、录像同步、多会话比较、游戏进程集成和游戏兼容性结论。
- 输入注入、宏、自动急停/开枪、游戏内存访问/注入、反作弊绕过始终不在范围内。

Linux 上不能用常规 PyInstaller 直接生成 Windows EXE；Windows 结果不能由 Linux 离线测试推出。
