# 第一阶段技术决策与实施计划

调研日期：2026-12-24。这是开发前决策记录，不能代替运行证据。

## 目标与推荐

推荐 **Python 3.13/3.14（普通 CPython，按目标系统验证并固定版本）+ tkinter/ttk + ctypes 调用 Windows Raw Input + PyInstaller**。标准库负责数据模型、统计、JSON/CSV 和本地文件；测试先用 unittest，避免为了测试引入整套工具链。实现前应先验证选定 Python/Tk/PyInstaller 组合，再固定依赖版本。

Linux 用于代码开发和不依赖 Windows 的核心测试；Windows 11 用于输入实测与 PyInstaller 打包。首个包采用 onedir 便携目录（其中包含 EXE），通过干净 Windows 验证后再考虑 onefile。EXE 不要求必须单文件，用户无需额外安装 Python。

**限制：常规 PyInstaller 不是跨系统编译器，Linux 上运行 PyInstaller 不能直接生成 Windows EXE。** 应在 Windows 11 机器上打包，或未来使用 Windows CI；即使 Windows CI 打包成功，真实 ATK RS6/游戏测试仍必须另做。不为交叉构建硬性引入 Wine 或复杂混合语言方案。

这是根据 Python 和简单 UI 范围作出的维护成本选择。Python 的后台 CPU、内存和事件处理延迟仍须测量；当前没有性能结果。只有真实测量发现采集瓶颈时才另行评估局部优化，不预先写 C++ 扩展。

| 方案 | Windows 输入/界面 | Linux → Windows 交付 | 当前决策 |
|---|---|---|---|
| Python + tkinter/ctypes | Raw Input 通过 ctypes；标准基础界面 | 核心 Linux 测试，PyInstaller 在 Windows 打包 | 推荐，符合项目语言和少依赖目标 |
| Python + PySide6 | 原生事件过滤与 UI/托盘较方便 | 同样需 Windows 打包及许可核查 | 界面需求扩大后的备选，本次不引入 Qt |
| C++17 + Win32 | 直接使用系统 API | MinGW-w64 可在 Ubuntu 交叉构建 | 不采用，不引入 C++ 工具链 |
| C# + .NET + WinForms | P/Invoke，UI 容易维护 | 可交叉定向，发行构建建议 Windows | 无需改变技术栈，暂不选 |
| Rust/Tauri 或 Electron | 需原生输入桥接 | 增加目标工具链、WebView/Chromium 或原生模块维护 | 对当前基础界面成本偏高，暂不选 |

参考：[tkinter](https://docs.python.org/3.13/library/tkinter.html)、[ctypes](https://docs.python.org/3.13/library/ctypes.html)、[PyInstaller 目标系统要求](https://pyinstaller.org/en/stable/operating-mode.html)、[MinGW Ubuntu](https://www.mingw-w64.org/getting-started/debian/)、[.NET Windows 定向](https://learn.microsoft.com/en-us/dotnet/core/tools/sdk-errors/netsdk1100)、[Electron 进程模型](https://www.electronjs.org/docs/latest/tutorial/process-model)。

## Windows 输入可行性与边界

使用 keyboard TLC（usage page 0x01 / usage 0x06）注册 Raw Input，以 RIDEV_INPUTSINK + 指定窗口在后台接收 WM_INPUT。不用 RIDEV_NOLEGACY、禁用系统热键、全局低级 hook 或输入拦截；不改变其他应用输入行为。注册失败必须显示错误，不能显示正在记录。处理 GetRawInputData 返回值和大小、扫描码、E0/E1、异常 overrun、设备移除及窗口消息清理。

白名单是应用过滤器：Raw Input 注册的是键盘类而非单个键。系统会把其他键的原始消息送到进程，程序必须在最早可行的位置丢弃，禁止写入日志、转成文本或进入统计。不能承诺进程从未收到非选定键；能承诺的是不保留、不导出、不解析文本。

使用 time.perf_counter_ns() 在接收线程靠近 WM_INPUT 入口处取样，保存整数相对纳秒和递增序号；Windows 上其底层使用 QPC。元数据保存实际时钟实现/分辨率和单位；UTC 仅用于会话标签。系统消息排队、USB 轮询及调度会影响接收时刻；不承诺微秒级端到端准确度。相同时间戳依序号确定处理顺序，报告“同一时间刻度”，不推断物理同时。

RAWKEYBOARD 没有可证明物理重按来源的字段。用每设备/扫描码的已观察状态区分 down / up / repeated_make：已有 down 且再次收到 make 时计为 repeated_make，不增加转换按下数、不重置按住起点。它可能是自动重复，也可能是其他上游行为，只报告分类规则，不声称检测到了物理敲击次数。

数据来源固定标为 windows_raw_input / received_at，不称作键盘内部传感器数据。SOCD、RT、DKS 可在固件阶段改变输出，Windows 数据无法重建被屏蔽的按键或处理前深度。游戏是否消费了该输入也未知。

官方依据：[Raw Input 概览](https://learn.microsoft.com/en-us/windows/win32/inputdev/about-raw-input)、[后台注册](https://learn.microsoft.com/en-us/windows/win32/api/winuser/ns-winuser-rawinputdevice)、[RAWKEYBOARD 字段](https://learn.microsoft.com/en-us/windows/win32/api/winuser/ns-winuser-rawkeyboard)、[QPC 说明](https://learn.microsoft.com/en-us/windows/win32/sysinfo/acquiring-high-resolution-time-stamps)、[Python 单调性能时钟](https://docs.python.org/3.13/library/time.html#time.perf_counter_ns)。

## MVP 范围

1. 普通用户运行，不默认提权/开机启动。开始、暂停、恢复、结束；主窗与任务栏标题清晰显示记录或暂停；关闭会结束并尝试保存，禁止无状态提示地隐藏后台记录。托盘只在实现简单且能可靠提示状态时加入，不作为首批任务前提。
2. 默认 WASD；使用静态按键列表勾选白名单，禁止“按任意键自动学习”或文本捕获。MVP 支持字母、数字、方向键、常用修饰/功能键，未实现的特殊键明确禁用。会话开始后冻结白名单。
3. 记录被选键的系统 make/break、重复分类、设备匿名会话 ID、扫描码/扩展标志、相对时间与序号。不同设备不得共享 down 状态；方向对统计按设备计算，避免两块键盘制造假重叠。
4. 会话结束后展示次数、完整按住时长的均值/中位数/最大值、相邻按下间隔、A/D 和 W/S 重叠区间与切换分布、总时长和有效记录时长。所有分母、样本数及排除项可见。
5. 本地历史目录；原始事件、会话元数据及派生报告分开，数据格式版本化；无需云端、账户或运行时联网。JSON 与 CSV 都能导出原始事件和报告；用户可删除应用内记录，已另存导出副本需自己删除。
6. 不实现磁轴深度采集、鼠标、评分、最佳急停阈值、时间轴或录像同步。

隐私边界：只选 WASD 仍可能在聊天中记录这些字母，无法自动识别密码/聊天语境。UI 与说明必须明确“切换到聊天、浏览器或密码输入前暂停”；不请求文本、窗口标题或剪贴板。锁屏自动暂停，恢复不自动开始；若要实现前台应用限定，另行评估，不擅自添加游戏进程检查。

## 状态与统计口径（先于实现固定）

- 原始观测与派生状态分开：控制边界、截断状态、缺失与重复均不能伪装成真实 up。
- 开始/恢复后状态为 unknown；没有可证明的已释放基线时，首次 make 标记 unknown_origin，其后重复与终止单独记录，不把这段加入完整按住时长或有效切换。观察到 break 后建立已释放基线。可在 UI 提示开始前先松开所有选定键，并在实现前提出可审查的系统状态基线方案；不能无标记假定所有键都是 up。
- 暂停即停止采集/保存键盘事件；关闭当前有效记录段。尚未释放的按住区间标为右截断。恢复开启新段，不拼接暂停前后的按住、重叠或切换。锁屏、休眠、设备移除、采集错误同样建立边界；禁止断言其后发生了真实释放。
- 只有同一设备、同一有效段中完整观测的 down/up 对进入完整时长统计。统计次数明确区分 raw_make_count、observed_down_count、repeated_make_count、unknown_origin_count、orphan_break_count、complete_hold_count、censored_count。不能把 observed_down_count 写成物理敲击次数。
- 按住区间使用半开区间 [down,up)，时长 up-down。A/D 或 W/S 的交集正长度区间计重叠；结束后一段重新相交才是新重叠。截断重叠另列，不混入完整分布。
- 切换定义：从仅旧键按下到仅反向键按下的一次方向变化。无重叠时，将旧键 release 与之后第一个相反键 down 配对；若旧键重新 down、遇边界或状态未知则取消候选。重叠时，第二键 down 后旧键先 up 且第二键仍按着，才完成切换；若第二键先 up，则只算重叠，不算切换。每个 down 最多归属一次切换。
- 切换间隔 Δ = 新方向 down - 旧方向 up；正值=先放后按，负值=先按后放，零=同一计时刻度。分 A→D、D→A、W→S、S→W 列次数/原始间隔/分布；零不声称物理同时。重叠时长与负 Δ 是不同指标，不能一般性视为相同。
- “不同按键间隔”最小口径为同设备/有效段相邻非重复、已知来源 down 的有向键对间隔；包括不同键，重复原键单列。不要无界计算所有事件两两组合。
- 空集合统计为 null/无样本，不输出 NaN/Infinity，不用 0 假装有效均值；偶数中位数为两个中间值的平均。原始相对纳秒保存为整数，导出 JSON 时说明 64 位整数消费注意，展示再转换毫秒。

## 最小架构与存储

四个边界足够：platform/windows 采集与时钟；core 状态/会话/统计；storage 本地持久化与导出；ui tkinter/ttk 窗口。Windows DLL 仅在 Windows 适配模块延迟加载，Linux 导入 core/storage 不得尝试加载 user32。核心接受事件及边界输入，不依赖 Win32，可由确定性样本重放。不要插件框架、微服务或提前开发第二/三阶段接口。

tkinter 必须只在主线程访问控件。Windows 消息循环在独立线程；控制命令与输入按确认顺序处理，暂停完成后不再持久化键盘事件。UI 用 after 定期取状态，只用于刷新界面，不能轮询代替采集。ctypes API 必须明确 argtypes/restype、64 位指针/回调类型、结构对齐、回调强引用及异常边界。

采集热路径只做时间戳、白名单、必要状态及入队，不刷新表格或同步落盘。单消费者保持控制事件和输入事件顺序。有界队列；溢出时必须停止/暂停并标记数据缺口，不能静默丢弃。写盘失败清晰报错，不显示已保存。后台分批追加 JSONL 原始事件；结束生成标准 JSON/CSV，报告可从原始记录重算。历史读取不把所有原始事件全载入内存；会话损坏显示不完整并尽力保留可读部分。

建议目录：%LOCALAPPDATA%/KeystrokeAnalyzer/sessions/<session-id>/ 下 metadata.json、events.jsonl、report.json。CSV 导出事件与统计用不同文件。UTF-8、固定小数点、CSV 正确转义；不存设备序列号或完整设备路径。应用正常运行时不上传任何数据。提交仓库前排除真实会话、凭据、构建缓存与二进制临时文件。

性能是待测目标：参考机上空闲/记录 10 分钟 CPU 平均 <1%（必须说明计量方式与机器）、30 分钟内存不持续增长、键盘高频重复不静默丢事件。数字是预算而非保证；不为追求数字牺牲完整性。必须记录实测值和条件。

## ATK RS6 磁轴接口研究

已确认普通版 RS6。ATK 官方产品说明介绍 RT、SOCD、DKS 和 ATK HUB；官方说明书指向厂商驱动。此次检查的产品页、官方说明书与 HUB 入口未发现足够实现第三方实时深度采集的公开 SDK/协议、许可和固件前后状态定义。HUB 是动态网页，文本检索不足以穷尽其能力，因此结论是 **尚未找到可靠公开接口**，不是断言厂商不存在接口。

| 层级 | 现在可观测 | 不应推断 |
|---|---|---|
| Windows Raw Input 输出 | 系统收到的 make/break、设备来源及接收时间 | 手指动作、游戏响应、固件处理前按键 |
| ATK 内部传感器 | 未确认公开第三方访问方法 | 毫米键程、RT 阈值穿越时刻 |
| RT/SOCD/DKS 前后状态 | 未确认可同时导出的公开接口 | 被抑制的反向输入及原始物理状态 |

后续研究需要官方 SDK/协议和使用许可、RS6 型号/固件支持矩阵、深度单位/采样率/时间戳语义、数据属于处理前还是处理后、读取是否会写入配置。先通过官方公开渠道寻证；未获接口不逆向或尝试私有写命令。Wooting 的公开 Analog SDK 说明此类接口在部分品牌存在，但不能当成 ATK 支持证据。

参考：[ATK RS6 官方介绍](https://www.atk.store/en-fr/blogs/news/built-with-aspas-atk-rs6-hall-effect-keyboard-live-now-with-exclusive-gifts)、[RS6 官方托管说明书](https://cdn.vxe.com/instructions/rs6%20GW/RS6.pdf)、[ATK HUB](https://hub.atk.pro/)、[Wooting 自有 SDK 文档](https://github.com/WootingKb/wooting-analog-sdk/blob/develop/docs/SDK_USAGE.md)。产品营销精度数字不作为本软件测量精度。

## 验证与交付门槛

推进顺序：Linux 核心测试 → Windows 11 Python 源码运行与普通桌面实测 → Windows 11 PyInstaller x64 打包/干净机验证 → Windows 11 游戏兼容观察 → Windows 10 独立验证。阶段之间的成功不能替代后续验证。

不保证 Vanguard 或任何反作弊认可。只用被动用户态接口并不等于获得许可。没有官方答复和实测证据时写“未确认”；遇阻断停止并记录，不提权、注入、隐藏或绕过。Windows 自动 CI 构建也不等于真实键盘/游戏实测。

项目当前使用名称 Keystroke Analyzer，许可证为 MIT（版权人 `friskchen0`）。创建 Release 前仍需核对版本、校验和、依赖许可证/通知、已知问题和真实验证矩阵；未经明确确认不发布 Release。
