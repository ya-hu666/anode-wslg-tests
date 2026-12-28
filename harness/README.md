# 运行边界与故障检查

## 哪些行为经过验证

- 真实 WSLg Claude Desktop 20.3155.2，1440×900 的隐藏 Windows 子会话。测试账户专属的发行版注册名为 Claude-WSL，使正式桥接脚本可以按原名称运行。它的 Windows 用户、注册表配置和磁盘路径与日常系统分别独立。不要在日常账户按这个名字手动执行终止或注销操作。
- 原生打开窗口支持中文或英文文件名字段。测试用 Windows Shell 的 [IExplorerBrowser](https://learn.microsoft.com/windows/win32/api/shobjidl_core/nn-shobjidl_core-iexplorerbrowser) 在测试账户窗口内显示文件夹。通过辅助功能树定位文件名和坐标，在子会话拖出。拖放前还会检查实际命中的进程和会话。
- 独立 Explorer.exe 进程未通过同账户验证。在已运行宿主 Shell 的子会话中，以测试用户调用 explorer.exe /separate 后，观测到的 Explorer 进程仍归宿主账户。当前通过的是同身份原生文件夹视图跨窗口拖放。跨账户拖入、微信、QQ、多屏、另存为及独立上传 API 需要其他专项验证。
- Anode 的编排进程与宿主用户共享文件权限。测试账户为普通本机用户，隔离范围包括测试 WSL 的网络、用户资料、输入与显示。Windows 系统服务和 Shell 仍然位于同一台机器。仅对可信源码运行本工具。

## 失败时检查

1. 检查日常 Linux 工作区是否在运行、固定出口检测是否新鲜并有有效租约。失败时禁止切换到 Windows 直连。默认模型列表模式下看到连接告警属于预期。探测请求失败时不自动重发。
2. 用 Get-ScheduledTaskInfo AnodeWslgTests-Guard 查看最近一次结果。Program Files 下 AnodeWslgTests 目录的 phase.txt 记录本轮阶段，正常顺序为 initial、protected、ready、restoring、restored。failure.txt 可能保留上一次启动错误。禁止同时运行旧版和新版测试。
3. 确认 CWDesktopTest 处于禁用状态、3389 没有 TCP 或 UDP 监听，RDP 和防火墙恢复到原状态。守护进程异常终止或断电可能中断清理。监听仍运行时保留阻断规则，先由管理员检查配置。不要直接删除防火墙规则。
4. 本机 LOCALAPPDATA 下的 Claude-WSL-Anode 保存 anode.exe、account.sid、test-logon.xml 及运行时临时目录。不要复制或提交这些内容。测试账户 AppData 下的 Claude-WSL-Test-Distro 是持久化磁盘。运行中只更新桥接程序，客户端版本以导入时为准。
5. 只有单次请求会从名称绑定的注册表项读取，受保护的任务脚本不接收命令行参数。普通测试用户没有任务编辑权。更新 task.ps1 时审阅全部变化，使用 LF 后重新计算 SHA-256 并同步安装器校验值。管理员手动执行 Upgrade 后才生效。
