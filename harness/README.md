# 运行边界与故障检查

## 分项回归

在独立测试仓库根目录运行 `python -B -m unittest discover -s harness` 可检查离线用例。模拟控件和图片只验证判定逻辑。

下列命令会通过受守护的 stdio MCP 启动真实隐藏桌面。逐项执行，先确认固定出口、守护任务空闲及被测检出。失败后停止，按文末说明检查恢复状态。

| 命令 | 判定范围 |
| --- | --- |
| `python -Bu harness/workflows.py handoff` | 两个 MCP 连接验证排队、跨租期续租、15 分钟空闲回收、恢复后领取与截图 |
| `python -Bu harness/workflows.py reopen` | 同一连接正常关闭后重开，两次读取 Explorer 控件 |
| `python -Bu harness/workflows.py idle` | 等待真实空闲回收，检查原因，再重开 |
| `python -Bu harness/workflows.py capture` | 检查截图能解码、尺寸为 1440×900 且非纯色 |
| `python -Bu harness/workflows.py compare --checkout anode-wslg` | 核对暂存的桥接源码哈希、双端窗口身份、截图、UIA、AT-SPI 及导入初始状态 |
| `python -Bu harness/workflows.py dialog --checkout anode-wslg` | 双端切换后，从 WSLg 的提示框按一次 Ctrl+U，检查原生文件名框的中文输入、退格、取消和零导入 |
| `python -Bu harness/workflows.py draft --checkout anode-wslg` | 在测试草稿末尾输入单字，检查段落文本和选区。直接 Unicode 输入尚未通过 |
| `python -Bu harness/workflows.py ime --checkout ime-wslg-fix` | 补齐专用离线发行版的 Fcitx 程序和数据，检查拼音状态、候选词上屏及选区。仅用于含输入法支持的可信检出 |

在 `anode-wslg` 的 `e70752b` 上，双端切换、后台文件选择器获焦、中文文件名读回、退格、取消和零导入已通过。另一次专项验证了选图、完整 Explorer 拖入、正式覆盖窗口命中、两份哈希与两张缩略图。未验证 Claude 拖出。Anode v0.11.5 单个执行任务最多 1800000 毫秒，WSLg 会话预留 180 秒用于收尾，按实际返回的剩余时间操作。

拼音用例会从无网络命名空间读取系统组件，只在离线测试发行版补齐缺失文件，保留这些文件以供后续测试。输入法状态不能证明字符已上屏。若文本不符或选区不明，立即停止，不自动重发按键或删除草稿。若返回清理未确认，先按下方故障检查核对系统状态，禁止开启新会话。

旧版 180 秒空闲配置下，正常关闭重开、自然回收后重开、1440×900 非纯色截图和双端只读检查均在真实隐藏桌面通过。调整时限后需重新验收。Linux 文档和输入框可能同时标记焦点，输入前必须同时核对前台进程、窗口和唯一可见且可编辑的焦点控件。文件名框中的 Unicode 输入不证明中文输入法组词或 Claude 草稿编辑成功。

启动时若守护任务正在运行，按本连接的队列状态等待，不接管已有桌面。关闭后须核对系统恢复结果。若 `cause` 为 `egress`，检查 `monitorFailure`。`status query timeout` 表示查询超时，无法据此确认 IP 变化。`probes=0/2` 表示没有探测端点确认预期 IP，至少需要两个独立端点。遇到 `stale` 或 `no lease` 时先恢复隔离工作区的出口核验，不得直连。

## MCP 交互调试的验证范围

在两个仓库的共同父目录按[接入说明](../README.md#codex-后台交互调试)加载 `anode_guard`。`debug_status` 同时返回本连接的 `active` 和全局的 `desktopBusy`、`waiting`、`recoveryPending`。发现占用时等待原任务结束，不要停止其他会话。

| 场景 | 已核对的结果 | 仍需单独验证 |
| --- | --- | --- |
| Windows 隐藏桌面 | 子会话与日常会话 ID 不同，查看器隐藏，指针保护开启。能截图、读取 Explorer 控件、点击和按键 | 宿主通知、多屏、不同 DPI |
| WSLg 原生文件选择器 | 以对话框宿主进程、窗口类及标题定位，确认焦点后输入测试文件名，读回文本并取消 | 打开文件并交付附件要跑专项回归 |
| 双端对照 | Windows 原版和 WSLg Claude 读取同一份模型列表，能并排显示和切换焦点。拖动标题栏后核对了窗口位置 | 双端模式下文件选择器可能未获焦。未确认焦点时停止输入。聊天、附件拖出和上传不在本次验证范围内 |

`guard_mcp.py` 在守护任务就绪后把本轮隐藏会话交给原生 Anode MCP。每次操作前后核对会话、租约和固定出口。不要在此期间运行 `runner.py` 或手动开启第二个服务。`reference.py` 只在核实过的子会话启动 Windows 对照客户端，使用本轮临时目录和回环模型服务。测试进程与宿主共享 Windows 账户权限，勿在其中打开个人文件。

关闭连接前先调用 `debug_stop`。如果出现清理错误，分别检查系统恢复和临时目录清理。守护任务的 `restored` 标记只证明系统恢复流程已完成，不能单独证明临时配置已删除。确认测试进程退出后再检查本轮目录，避免删除其他会话、持久发行版或专用凭据。

## 哪些行为经过验证

- 真实 WSLg Claude Desktop 20.3155.2，1440×900 的隐藏 Windows 子会话。测试账户专属的发行版注册名为 Claude-WSL，使正式桥接脚本可以按原名称运行。它的 Windows 用户、注册表配置和磁盘路径与日常系统分别独立。不要在日常账户按这个名字手动执行终止或注销操作。
- 原生打开窗口支持中文或英文文件名字段。默认的 `--source explorer` 要求出现新的 `CabinetWClass` 窗口，并通过 UI Automation 找到本轮唯一的拖放样本。脚本在子会话中核对实际窗口进程的路径、所有者和命中位置，按住鼠标跨窗口拖动，检查松开时命中正式覆盖窗口。
- `--source folder-view` 用 Windows Shell 的 [IExplorerBrowser](https://learn.microsoft.com/windows/win32/api/shobjidl_core/nn-shobjidl_core-iexplorerbrowser) 在测试账户内显示原生文件夹视图，供单独对照。两种模式都要通过 Linux 文件哈希和真实 Claude 缩略图检查。
- 本次覆盖单个合成 PNG 的拖放。跨账户直接 OLE 拖入、微信、QQ、多屏、另存为及独立上传 API 均不在通过范围内。
- `exercise.focus_explorer(session, folder)` 会连续三次核对本轮 Explorer 的窗口、进程和前台状态。拖放时保留可见的 Claude 目标。单独验证后台提醒时可传入 `minimize=client_window`，先最小化已核验的 Claude 窗口，再确认 Explorer 持续处于前台。身份变化或超时会中止测试，不会重新按回车或切换到日常桌面。
- Anode 的编排进程与宿主用户共享文件权限。测试账户为普通本机用户，隔离范围包括测试 WSL 的网络、用户资料、输入与显示。Windows 系统服务和 Shell 仍然位于同一台机器。仅对可信源码运行本工具。

## 为什么让 Explorer 和 OLE 接收窗口使用同一账户

本机对照测试中，`explorer.exe /separate` 仍由子会话的 Shell 所有者处理。把文件放到两个账户都能通过路径检查的目录后，鼠标可以命中测试账户的覆盖窗口，但该窗口没有收到 `DragEnter`。把接收窗口移到 Explorer 的账户下，观察到 `DragEnter` 和 `Drop`，Linux 收到文件，Claude 也出现了附件。另一个独立的限制是测试账户能读取已授权的 PNG，却可能无法检查宿主个人目录的上级路径。无需放宽目录权限或系统 OLE 策略。

| 隐藏子会话中的组件 | 运行身份 |
| --- | --- |
| 完整 Explorer、拖放覆盖窗口、源文件检查和读取 | 启动 Anode 的用户 |
| 原生文件选择器、测试版 WSL 注册、WSLg Claude、拖放接收进程 | CWDesktopTest |

测试工具直接加载被测检出的 `Desktop-Drop.cs`。只有 Explorer 端临时编译的 `Clipboard-Files.cs` 在原有 `peer.Start()` 前插入一次 [ExplorerPeer.Bind](ExplorerPeer.cs)，用于配置 Windows 进程登录身份。它只接受本轮 PNG、系统目录下的 `wsl.exe` 和固定的离线 `drop select` 命令。凭据使用现有 DPAPI 配置，子进程只继承必要的环境变量。文件按原协议流过标准管道，没有预先把拖放样本复制到测试账户的个人目录。启动点或命令不匹配时停止并核对源码。正式项目、系统守护脚本和安装配置不变。

## 单次回复和后台提醒

先按仓库说明配置守护任务、专用测试账户和离线 WSLg。日常 Linux 隔离工作区需要通过固定出口校验，专用测试配置 `~/.local/state/claude-wsl-gateway-tests/Claude-3p/claude-code` 需要已有完整的 Claude Code 缓存。确认没有其他隐藏会话占用。将 `CLAUDE_WSL_ROOT` 设为含有 `outputs/Preview-Shell.cs` 的实际被测检出，先核对分支、工作区和 `outputs/Desktop-Drop.cs` 的 SHA-256。在独立测试仓库根目录运行。

| 命令 | 行为 |
| --- | --- |
| `python -B -m unittest discover -s harness` | 离线回归，无需启动桌面 |
| `python -Bu harness/reply.py` | 真实模型列表，本地模拟连接探测和聊天回复，检查后台提醒 |
| `python -Bu harness/reply.py --center` | 横幅未命中时，在隐藏会话内用 Win+N 检查本轮通知 |
| `python -Bu harness/reply.py --menu` | 仅限本地模拟回复。测试代码展开托盘菜单，核对命中“返回 Claude”后点击，检查同一 Claude 窗口重新获焦。此项不覆盖展开托盘的手势或通知横幅 |
| `python -Bu harness/reply.py --live-chat` | 仅获明确授权后使用。最多一次真实连接探测和一次真实纯文字请求，两次都可能计费 |

离线镜像不能自行下载 Claude Code。脚本在无外网的网络命名空间内以普通用户读取专用缓存，核对版本、目录、回执、文件大小及 SHA-256，只传递可执行文件和必要元数据。接收端复核哈希，程序保留在专用测试发行版。当前会话的中转文件随会话回收。测试使用 XIM、AT-SPI 和被测项目的托盘源码。临时编译时记录事件、在通知末尾附加本轮标记并关闭离线测试机的托盘网络轮询。独立守护仍持续校验真实出口。不要关闭隔离或为测试机开启网络。

测试只在隐藏会话中输入随机短句。先验证最后一轮流式用户消息包含精确文本块且无附件，再最小化 Claude 并确认完整 Explorer 稳定处于前台。主进程只按模型列表和已知短句重建单条请求，不转发原始正文、历史、系统提示、工具或附件。连接或回复失败后不重发。原有 `runner.py` 的默认行为和 `--send` 保持不变。

回复内容通过校验并送达客户端、Windows 发出显示回执、用户点击后原窗口重新获焦是三项独立证据。仅在 Shell 控件中找到本轮唯一可见提示且命中检查通过时点击。若显示 `Click not verified`，脚本自行恢复窗口，点击返回仍未验证。不要根据托盘回执推断用户看到了横幅或已点击。

在 Claude-WSL 的 `a5f5581` 检出上，真实网关返回的 `ok` 已在聊天页显示。两次提醒事件只产生一次显示请求和一次 Windows 回执。另一次本地模拟中，点击展开的托盘菜单项后，原 Claude 进程的同一窗口重新获焦。隐藏会话中未定位到可点击的通知横幅，Win+N 也没有提供可核实的本轮通知。

## 失败时检查

1. 检查日常 Linux 工作区是否在运行、固定出口检测是否新鲜并有有效租约。失败时禁止切换到 Windows 直连。默认模型列表模式下看到连接告警属于预期。探测请求失败时不自动重发。
2. 用 Get-ScheduledTaskInfo AnodeWslgTests-Guard 查看最近一次结果。Program Files 下 AnodeWslgTests 目录的 phase.txt 记录本轮阶段，正常顺序包含 initial、profiles、protected、ready、restoring 和 restored。profiles 记录本轮临时开启的防火墙配置，收尾阶段分别记录 RDP 是否禁用以及 TCP 或 UDP 是否仍在监听。failure.txt 可能保留上一次启动错误。禁止同时运行旧版和新版测试。
3. 确认 CWDesktopTest 处于禁用状态、3389 没有 TCP 或 UDP 监听，RDP 和防火墙恢复到原状态。守护进程异常终止或断电可能中断清理。监听仍运行时保留阻断规则，先由管理员检查配置。不要直接删除防火墙规则。
4. 本机 LOCALAPPDATA 下的 Claude-WSL-Anode 保存 anode.exe、account.sid、test-logon.xml 及运行时临时目录。不要复制或提交这些内容。测试账户 AppData 下的 Claude-WSL-Test-Distro 是持久化磁盘。运行中只更新桥接程序，客户端版本以导入时为准。
5. 只有单次请求会从名称绑定的注册表项读取，受保护的任务脚本不接收命令行参数。普通测试用户没有任务编辑权。更新 task.ps1 时审阅全部变化，使用 LF 后重新计算 SHA-256 并同步安装器校验值。管理员手动执行 Upgrade 后才生效。


### Anode 启动检查

守护报告 `ready` 后，控制端检查 TermService、UmRdpService、3389 的 TCP 监听进程以及当前父会话是否已有子会话。只有确认没有子会话时才向 `127.0.0.1:3389` 发起一次限时 2 秒的 TCP 连接，随即关闭，不发送凭据或应用数据。启动前再次检查守护阶段和出口监控。检查失败时走原有清理流程，不重试、不改防火墙。

`RDP loopback TCP timeout` 表示启动前的本机探测超时。探测成功只能确认当时的 IPv4 回环可达性。Anode 返回非零退出码时，控制端检查同一时段 RDPClient 日志中的 1026 事件。仅出现一条且原因为 516 时报告 `concurrent RDP TCP timeout (516)`，仍需核对事件是否属于本次启动。其余情况按已知错误文本给出认证、会话创建、启动超时或未知分类，不转发原始输出和事件正文。无需重装守护，新建的 MCP 连接会加载新版控制端。

### 守护恢复超时

关闭 RDP 后，守护最多进行 45 次检查，间隔 1 秒。连续 3 次确认 RDP 已禁用、3389 无 TCP 和 UDP 监听后，再检查测试账户和本轮规则。控制端最多等待 80 秒。若出现 `recovery pending`，停止桌面测试，保留队列和防火墙保护。

先确认计划任务已空闲、没有其他会话、专用账户已禁用、RDP 已关闭且 3389 持续无监听。由管理员核对 Program Files 中的 phase.txt、两条规则和本轮配置记录后，在独立仓库执行 `.\Manage-Guard.ps1 -Mode Repair -RunId <phase.txt中的32位标识>`。只允许修复最后一轮匹配的失败记录。旧版缺少 profiles 时，必须从该次测试前的可信记录核实哪些配置原本关闭，再用 `-LegacyProfiles` 明确指定。无法核实时保留保护，禁止猜测。

修复成功会追加 `repaired`。再查询 `debug_status`，确认 `recoveryPending=false` 且系统检查通过后再开始下一轮。离线回归用 `powershell.exe -NoProfile -File harness/Test-GuardRecovery.ps1`，覆盖监听延迟、短暂消失后重新出现、持续异常、账户未禁用、规则不匹配和部分恢复失败。
