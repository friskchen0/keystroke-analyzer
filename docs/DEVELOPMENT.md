# 开发与测试说明（P0）

## 当前范围与状态

本目录目前只有 P0 的离线核心、单元测试和文档。**尚未实现** Windows Raw Input 采集、tkinter/ttk UI、本地存储/历史、JSON/CSV 导出、PyInstaller 打包或任何真实键盘输入路径。真实采集和 Windows 验证均为 unrun。

- 运行环境（本地验证）：Linux x86_64，CPython 3.14.4，`unittest` 标准库。
- 代码使用 `enum.StrEnum` 等 Python 3.11+ 特性，但当前只在 CPython 3.14.4 上运行过测试；未对其他 Python 版本作兼容声明。最终运行时版本由 Windows 打包任务验证并固定。
- 无第三方 Python 依赖，无 `requirements.txt`。本批未安装系统包，也未修改虚拟环境。
- `tkinter` 只做过导入能力检查（Tk 8.6），没有 GUI 运行验证。`pytest`、PyInstaller 和 `ctypes.windll` 在当前 Linux 环境不可用/未安装，本批不依赖它们。
- 当前目录没有 Windows API、C++、数据库、插件系统或 Web 服务。

## 测试

在项目根目录执行：

```bash
python3 -m unittest discover -s tests -t . -v
```

最近一次本地完整日志：`reports/logs/P0-unittest.log`；环境检查日志：`reports/logs/P0-environment.txt`。测试完全离线，使用内存中的确定性事件、整数纳秒时间戳和 `unittest`，不调用 SendInput、不打开设备、不注入 OS 输入。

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
tests/
  support.py         确定性事件脚本（只供测试）
  test_required_samples.py
  test_classification_and_boundaries.py
  test_input_contract.py
  test_statistics.py
  test_replay.py
  test_imports.py
reports/
  P0.md
  logs/
docs/
  DEVELOPMENT.md
```

规划中的 `storage`、`platform/windows`、`ui` 目录留待后续任务，不提前建空框架。

## 核心输入契约

`KeyInput` 字段为：`seq`、`t_rel_ns`、`device_id`、`scan_code`、`extended`、`key`、`action`。`Action` 只有 `MAKE`/`BREAK`。核心输出 `CoreEvent` 另带 `segment_id` 和派生 `classification`。扫描码和扩展标志保留为原始字段；P0 不校验扫描码到按键的 Windows 映射。状态隔离键是 `(device_id, key)`。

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

## 测试组织

- `tests/support.py` 的 `SessionScript` 只用于测试，自动递增 `seq`，不接触 OS。
- 测试全部检查具体计数值、均值/中位数/最大值、Δ 符号、重叠、边界标记和错误类型，不只验证“没抛异常”。
- 固定 ms 样例先送入基线 up 事件，再整体加正偏移；断言的是时长、Δ、重叠与计数，而不是被偏移后的绝对时间。
- 新测试必须继续使用离线事件和确定性时钟值。不要添加 SendInput、真实键盘、GUI 或网络调用。

## 尚未实现

Windows Raw Input、真实采集时钟 `time.perf_counter_ns` 的接入、Windows 设备/扫描码映射、暂停/恢复控制消息线程、存储、JSON/CSV、UI、打包、性能测量、鼠标、键盘深度、时间轴/录像同步和评分均未实现；`docs/WINDOWS_TEST_PLAN.md` 中的项目全部尚未实机通过。Linux 上无法用常规 PyInstaller 生成 Windows EXE。
