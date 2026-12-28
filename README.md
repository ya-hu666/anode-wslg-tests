# Anode WSLg Tests

用独立 Windows 标准账户和 [Anode](https://github.com/skulitom/Anode) 隐藏子会话验证真实 WSLg Claude Desktop。一次安装守护任务，后续用普通权限启动。测试键鼠事件留在子会话，不向日常桌面发送输入，不读写日常剪贴板。

这是单独维护的测试工具。被测的 Windows 和 Linux 桥接代码从本地 [Claude-WSL](https://github.com/Claude-WSL2/claude-wsl) 源码读取。仓库不含 Claude 客户端、Anode 二进制、WSL 镜像、个人资料或网关凭据。

## 已部署主机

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
