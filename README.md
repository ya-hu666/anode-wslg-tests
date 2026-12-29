# Anode WSLg Tests

用独立 Windows 标准账户和 [Anode](https://github.com/skulitom/Anode) 隐藏子会话验证真实 WSLg Claude Desktop。一次安装守护任务，后续用普通权限启动。测试键鼠事件留在子会话，不向日常桌面发送输入，不读写日常剪贴板。

这是单独维护的测试工具。被测的 Windows 和 Linux 桥接代码从本地 [Claude-WSL](https://github.com/Claude-WSL2/claude-wsl) 源码读取。仓库不含 Claude 客户端、Anode 二进制、WSL 镜像、个人资料或网关凭据。

## Codex 后台交互调试

在已部署守护任务的机器上，从包含本仓库和被测检出的上级工作区打开 Codex。使用项目级 `anode_guard` 连接。它通过标准输入输出转发到原生 Anode MCP，加载工具列表和查询状态都不会启动桌面。无需常开 RDP，无需运行 `anode setup` 或注册第二个 Anode 服务。

| 操作 | 参数 | 用途 |
| --- | --- | --- |
| `debug_status` | `{}` | 查看本连接的会话、测试进程和剩余时间 |
| `debug_start` | `{"mode":"desktop"}` | 在隐藏 Windows 桌面打开测试文件夹，检查窗口、输入和拖动 |
| `debug_start` | `{"mode":"wslg","checkout":"anode-wslg"}` | 启动指定检出的 WSLg Claude、原生对话框桥和完整 Explorer |
| `debug_start` | `{"mode":"wslg","checkout":"anode-wslg","compare":true}` | 加开使用临时配置的 Windows 原版 Claude，复用同一份模型列表 |
| `debug_stop` | `{}` | 关闭本轮桌面，等待守护任务恢复，清理临时文件 |

1. 启动前核对被测分支、未提交改动和 `outputs/Desktop-Drop.cs`。示例目录仅用于基线。只对已审阅的可信检出使用此工具，检出必须是工作区的直接子目录。两种模式都需要日常隔离工作区运行且固定出口核验通过。若其他任务已占用，等待它结束。启动失败后不得改用前台。
2. 用 `seat_windows` 对照进程号和窗口 ID，再用 `seat_observe` 或 `seat_screenshot` 查看状态。窗口截图坐标以 1440×900 为准。控件支持 `seat_element` 和 `seat_wait`。有焦点切换时先用 `seat_window`，再重新检查窗口和控件焦点。尤其注意 Ctrl+U 后文件选择器可能已打开但未获焦，按 `dialogHost`、`#32770` 和标题共同定位。不要根据标题猜测焦点或重放结果不确定的输入。
3. 可用 `seat_click`、`seat_key`、`seat_type`、`seat_move`、`seat_scroll` 和 `seat_drag`。每次操作后检查实际结果。拖动工具返回成功只能说明发出了手势。要验证附件交付，仍需使用下方专项回归检查命中、哈希和缩略图。只操作测试文件，勿发送聊天、登录或上传资料。
4. 无论成功或失败，都在同一连接调用 `debug_stop`，核对 `restored` 和[故障检查](harness/README.md#失败时检查)。默认空闲 180 秒或从启动起 660 秒后回收，会等待正在执行的操作结束。正常断开会请求关闭。进程被强制终止时由原有系统任务恢复系统设置，仍需检查残留进程和文件。

系统守护任务、专用用户、锁、出口监控和离线 WSL 与下面的回归脚本共用。临时 RDP 和防火墙切换仍可能影响本机服务。Anode 与宿主共享账户权限及 Windows 网络，隐藏桌面不提供文件安全隔离。MCP 不开放任意执行命令、宿主桌面切换、共享剪贴板或全局停止。正常调试期间保持查看器隐藏。Windows 对照进程用独立目录接收仅限本机的模型列表，不提供推理转发。

### 在其他已部署工作区配置

在本仓库根目录用 Python 3.10+ 运行 `python -m pip install -r requirements-mcp.txt`。建议用独立虚拟环境，运行 `python -IB -c "import mcp, PIL, sys; print(sys.executable)"` 确认隔离模式可导入依赖。将输出的解释器路径和本仓库的脚本绝对路径填入下方示例，加入受信任的上级工作区 `.codex/config.toml`。不要提交本机配置。

在上级工作区运行 `codex mcp get anode_guard`，重新打开该工作区会话并调用 `debug_status`。新连接应返回 `active=false` 和 `state=idle`。直接从嵌套的 Git 仓库打开项目时可能不加载上级配置。双端对照还要求本机有 Windows Claude MSIX，被测检出的 `work/tests/background-desktop.py` 包含 `windows_exe` 和 `environment`。

```toml
[mcp_servers.anode_guard]
command = 'C:\Python310\python.exe'
args = ['-IBu', 'D:\src\anode-wslg-tests\harness\guard_mcp.py']
env_vars = ["ProgramFiles", "COMPUTERNAME", "USERDOMAIN", "ComSpec", "WINDIR", "LOCALAPPDATA", "APPDATA", "USERPROFILE", "TEMP", "TMP", "SystemRoot"]
startup_timeout_sec = 30
tool_timeout_sec = 240
enabled = true
```

在本仓库运行 `python -B -m unittest discover -s harness -p "test_*.py"` 做离线检查。要停用交互入口，先结束本轮会话，再把上面的 `enabled` 改为 `false` 并重新进入工作区。下面的专项回归仍可独立使用。

## 已部署主机的选图和拖入专项回归

在普通 PowerShell 中，从本仓库根目录运行。把路径换成要测试的可信源码检出。

```powershell
$env:CLAUDE_WSL_ROOT = 'D:\src\claude-wsl'
python -Bu harness/runner.py
```

默认从隐藏子会话中的**完整 Windows 文件资源管理器**拖动文件。可用 `python -Bu harness/runner.py --source folder-view` 单独回归原来的 `IExplorerBrowser` 文件夹视图。两条路径独立验证，任一失败都会停止，不会自动改用另一条路径或日常桌面。已安装守护任务的机器无需重新授权。

默认只读取真实模型列表。客户端可能提示连接失败，因为默认阻止推理。加 `--send` 最多允许一次内置连接探测，最多生成一个 token，可能计费。两种模式都不提交聊天或将图片发给网关。

1. 先核对日常 Linux 隔离工作区的固定出口、探测结果和内核租约。运行期间持续检查，失败停止，禁止直连。
2. 临时阻断外部 TCP 和 UDP 3389，启用 RDP、测试账户和隐藏子会话。测试 WSL 使用 `networkingMode=none`，只收模型数据和临时凭据。网关请求经日常 Linux 隔离工作区发出。
3. 用 Ctrl+U 打开真实 Claude 的 Windows 原生文件选择器，通过 UI Automation 选取合成 PNG。再从新开的 `explorer.exe` 窗口拖出第二张 PNG，松开在 WSLg Claude 窗口上。Windows Shell 负责生成 OLE 数据对象。
4. 核对来源和覆盖窗口的身份、松开时的窗口命中、Linux 收到的两个文件的 SHA-256 和 Claude 输入框内两张缩略图。移除草稿与样本，关闭测试发行版和子会话，禁用账户并恢复防火墙、RDP。

用 `python -B harness/test_safety.py` 运行离线检查。它不会启动守护任务、操作桌面或连接网关。

## 首次安装

适用环境为 Windows x64 专业版、已允许 RDP 子会话、WSL2 和 WSLg、Windows PowerShell 5.1、Python 3.10+。日常用户需要管理员资格，日常测试请使用普通权限。当前要求 RDP 已关闭、3389 空闲，TermService 和 UmRdpService 已运行。测试期间会临时启用防火墙配置，可能影响其他服务。工作区应已安装 Claude Desktop，镜像生成针对 Ubuntu 24.04 x86-64 和 Python 3.12，预留约 7 GB 空间。

1. 安装依赖 `python -m pip install -r requirements.txt`，设置上面的环境变量。参考的被测版本为 [e70752b](https://github.com/Claude-WSL2/claude-wsl/tree/e70752bfcb710e08fd86fdf6bc1b5e2a3b7837d0)。
2. 下载 [Anode v0.11.5](https://github.com/skulitom/Anode/releases/tag/v0.11.5) 的 Windows x64 包。用 `gh attestation verify anode-windows-x64.zip --repo skulitom/Anode --source-ref refs/tags/v0.11.5` 校验，将 anode.exe 和 LICENSE 解压到 `%LOCALAPPDATA%\Claude-WSL-Anode`。入口还会检查可执行文件哈希。用 `anode doctor` 检查子会话。
3. 在 Windows Claude 选择 HTTPS 第三方 Gateway。用 `python -B harness/runner.py --configure-gateway` 在交互终端配置测试 Key。已有兼容 DPAPI 配置可直接复用。不要在命令行传入密钥。
4. 审阅 [安装器](Manage-Guard.ps1) 和 [守护脚本](harness/task.ps1)。用同一 Windows 用户在仓库根目录执行下方安装命令，确认 UAC。已有兼容的 CWDesktopTest 账户和发行版可直接进入日常测试，无需重复导入。
5. 新主机执行一次 `python -Bu harness/runner.py --provision`。它只导入指定系统文件，保留专用资料。首次引导适配英文 Engineering 角色选择页。遇到不同页面、分辨率或身份时停止。验证过已部署环境，未在另一台全新主机复跑完整引导。

```powershell
$script = (Resolve-Path .\Manage-Guard.ps1).Path
Start-Process powershell.exe -Verb RunAs -Wait -ArgumentList ('-NoProfile -File "' + $script + '" -Mode Install')
```

## 授权和卸载

计划任务 `AnodeWslgTests-Guard` 按需运行，无登录或定时触发器。管理员安装受保护的固定脚本到 Program Files。任务使用 SYSTEM，安装用户只有任务读取和执行权限，管理员与 SYSTEM 保有管理权。普通请求只有随机编号、进程号和时间戳。守护进程核对请求用户、控制器所有者和测试账户 SID。它不执行检出中的命令，也不加载测试用户写入的脚本。控制器退出、释放请求或达到 20 分钟时恢复设置。任何以安装用户身份运行的进程都可能请求这项固定操作，请仅用于可信开发机。

在普通 PowerShell 中使用下方命令卸载守护任务。先结束测试。仅删除任务和守护文件，保留禁用的测试账户、专用系统和凭据。升级受保护脚本时将 Uninstall 改成 Upgrade，重新确认 UAC。普通测试代码更新无需重新安装。

```powershell
$script = (Resolve-Path .\Manage-Guard.ps1).Path
Start-Process powershell.exe -Verb RunAs -Wait -ArgumentList ('-NoProfile -File "' + $script + '" -Mode Uninstall')
```

更多信息见[运行边界与故障检查](harness/README.md)。源自 Claude-WSL 的测试代码按 [MIT](LICENSE) 保留原始版权声明。
