# 运行边界与故障检查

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

## 失败时检查

1. 检查日常 Linux 工作区是否在运行、固定出口检测是否新鲜并有有效租约。失败时禁止切换到 Windows 直连。默认模型列表模式下看到连接告警属于预期。探测请求失败时不自动重发。
2. 用 Get-ScheduledTaskInfo AnodeWslgTests-Guard 查看最近一次结果。Program Files 下 AnodeWslgTests 目录的 phase.txt 记录本轮阶段，正常顺序为 initial、protected、ready、restoring、restored。failure.txt 可能保留上一次启动错误。禁止同时运行旧版和新版测试。
3. 确认 CWDesktopTest 处于禁用状态、3389 没有 TCP 或 UDP 监听，RDP 和防火墙恢复到原状态。守护进程异常终止或断电可能中断清理。监听仍运行时保留阻断规则，先由管理员检查配置。不要直接删除防火墙规则。
4. 本机 LOCALAPPDATA 下的 Claude-WSL-Anode 保存 anode.exe、account.sid、test-logon.xml 及运行时临时目录。不要复制或提交这些内容。测试账户 AppData 下的 Claude-WSL-Test-Distro 是持久化磁盘。运行中只更新桥接程序，客户端版本以导入时为准。
5. 只有单次请求会从名称绑定的注册表项读取，受保护的任务脚本不接收命令行参数。普通测试用户没有任务编辑权。更新 task.ps1 时审阅全部变化，使用 LF 后重新计算 SHA-256 并同步安装器校验值。管理员手动执行 Upgrade 后才生效。
