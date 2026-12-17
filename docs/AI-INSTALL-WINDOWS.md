# 让 AI 协助安装 0.7.18

[手动安装和下载](../README.md#加入区服) · [更新与修复](GAME-REPAIR.md) · [使用 Mod](MOD.md)

请先准备能独立运行的 TapTap 或哔哩哔哩国服 PC 1.1.12。完整邀请只在启动器里填写。下面的提示可交给能够操作 Windows 的助手。

```text
请在我的 Windows 10/11 x64 电脑上安装 OF Launcher 0.7.18，保留现有游戏、存档、配置和 Mod。

1. 检查下载目录是否已有完整包和同名校验文件。缺少时从以下官方地址下载。
https://github.com/YCLiuge/OF_SF_Launcher/releases/download/launcher-cpp-v0.7.18/OFLauncher-0.7.18-Windows-x64.zip
https://github.com/YCLiuge/OF_SF_Launcher/releases/download/launcher-cpp-v0.7.18/OFLauncher-0.7.18-Windows-x64.zip.sha256
2. 用 PowerShell 的 Get-FileHash -Algorithm SHA256 核对 ZIP 与校验文件。预期摘要为
26a1e337b875b5e360468488f91d36695c8a9a04bac79dc755cfe1d352611926
未通过时停止解压和运行，告诉我具体原因。
3. 解压到新的、可写的短路径。确认 OFLauncher.exe、OverField-Server、host 和 stock-client 位于同一目录。运行 OFLauncher.exe，选择游戏平台安装目录中的 launcher.exe。若发现多个渠道，让我选用哪一个。
4. 由我在启动器内填写完整邀请、账号、密码及验证码并点「登录并启动」。无需把这些内容发到聊天、截图或脚本中。证书或指纹异常时停下核对，不更改安全设置。保留现有 Mod 选择。
5. 告诉我程序位置、摘要核对结果和实际观察到的启动阶段。只有看到角色选择或场景时才记为成功。出现错误时提供脱敏提示和下一步检查建议。
```

## 常见问题

首页「启动日志」在下一次登录时会被替换。求助前使用「复制日志」或「另存为…」保存脱敏内容，并附上最后一个阶段、渠道和游戏提示。请勿发送完整邀请、账号信息、原始游戏日志或含个人资料的截图。

| 现象 | 处理 |
| --- | --- |
| 解压报 CRC 或校验不符 | 从[发行页](https://github.com/YCLiuge/OF_SF_Launcher/releases/tag/launcher-cpp-v0.7.18)重新下载同一版本的 ZIP 和校验文件。 |
| 找不到本体 | 从游戏平台打开安装位置，选与 `launcher_Data` 同目录的 `launcher.exe`。 |
| 文件被安全软件隔离 | 查看 Windows「保护历史记录」，核实下载来源和摘要，将具体提示反馈给维护者。 |
| 连接失败或提示 12029 | 核实网络、完整邀请和端口。HTTPS 默认端口为 18443，服主明确开放的局域网 HTTP 默认为 18881。若同服自动切线失败，向服主索取可用邀请。 |
| 证书不匹配 | 核对完整邀请、指纹和 CA 来源。请服主确认最新证书后重试。 |
| 配置信息获取失败 | 退出游戏，确认原版本体可独立启动，再从完整便携包重新选择本体。 |
| 卡在检查资源或日志提示损坏 | 退出游戏，按[渠道修复](GAME-REPAIR.md)。若提示「已交接给游戏」，另记游戏内最后一条提示。 |
| 进度像新号或少了角色 | 先核对区服和角色 UID，保留原存档。日志提示「已切回原版清单」时，重新解压完整包。提示「使用本机清单」时，记录游戏渠道及补丁版本供维护者核对。 |
| 联机成功但没有 Mod | 查看「启动日志」中的实际模式，按[受管 Mod 排查](MOD.md)检查区服版本。 |
