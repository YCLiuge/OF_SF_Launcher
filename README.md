# OF Launcher 0.7.19

Windows 10/11 x64 联机启动器，支持《开放空间》TapTap 和哔哩哔哩国服 PC 1.1.12。

**[完整便携包][zip]** · [SHA-256 校验文件][sha] · [发行说明][release] · [让 AI 协助安装](docs/AI-INSTALL-WINDOWS.md)

**从旧版升级**　请把完整 ZIP 解压到新目录。只换 EXE 会漏掉登录组件和组队消息转发器。原版游戏和账号可以沿用，无需重装或删除 Mod。

**0.7.19 更新**　罗塔花园广场会按区服设置显示日常或万圣节布景。切换后完整退出并重启游戏即可生效。普通和受管 Mod 模式都支持，家园家具与海上舞台不受影响。组队靠近信标时，启动器会转发就位和离开消息。

## 加入区服

1. 准备能正常打开的游戏本体和服主发来的完整邀请。下载 ZIP 和校验文件，在下载目录运行下方命令，核对 SHA-256。

   ```powershell
   Get-FileHash -Algorithm SHA256 -LiteralPath '.\OFLauncher-0.7.19-Windows-x64.zip'
   ```

2. 完整解压到新的短路径，运行 **`OFLauncher.exe`**。在启动器里选中游戏平台安装目录的 **`launcher.exe`**。已有玩家包可用「关联玩家包…」选择 `player-settings.json` 或 `Client\launcher.exe`。
3. 将完整 HTTPS 邀请粘贴到「区服地址或邀请」，保留端口及已有的 `#ofsf=` 指纹。服主另发私有 CA 时，核对来源后在「游戏设置 → 高级设置 → 区服 CA 证书」选择该文件。
4. 用该区服的账号「登录并启动」，首次可点「注册账号」。启动器会在游戏所在磁盘准备独立联机缓存并复用原版资源。首次准备可能需要几分钟。

登录前连接失败时，启动器可为带匹配指纹的指定邀请尝试同服备用线路。自定义 CA、局域网和普通自建服使用原入口。需要帮助时点首页「连接帮助」，或在游戏设置中按 F1。

## 常用操作

| 想做什么 | 从哪里开始 |
| --- | --- |
| 启用受管 Mod | 退出游戏，在「游戏设置」勾选「启用受管 Mod」并保存，重新登录。手动同步只预下载。功能随区服签发版本更新。[入口、表情和联机玩法](docs/MOD.md) |
| 保留自定义插件 | 在「游戏设置」使用「导入文件…」或「替换文件…」。替换前保留自己的原文件。 |
| 更新或修复游戏 | TapTap 国服点「更新与修复」，查看下载量后再确认。其他渠道使用原平台修复。[文件范围与备份](docs/GAME-REPAIR.md) |
| 导入个人存档 | 在登录页填写区服和账号，点「导入存档」，选择备份 ZIP、`snapshot.json` 或导出目录，预览角色后确认。 |
| 排查启动问题 | 首页「启动日志」会显示当前阶段。重新登录前先复制脱敏日志。[常见问题](docs/AI-INSTALL-WINDOWS.md#常见问题) |

右下角自更新只替换启动器 EXE。需要升级随包组件时，请把完整便携包解压到新目录，保留旧版和存档。

## 受管 Mod

已开启受管 Mod 的玩家重新登录即可同步区服更新。左 Alt+7 打开共看，左 Alt+8 打开表情，左 Alt+9 打开原控制台。[更新、共看和退出](docs/MOD.md)

## 本机开服

完整包的「本地开服 → 启动本地服」会启动随包 Rust 服务端和 PostgreSQL。就绪后点「加入本机服」，或「复制邀请」给同一局域网的朋友。管理网页和内置数据库只在本机开放。

关闭启动器后服务仍会运行。请用「停止服务」保存并关闭。运行数据位于 `%LOCALAPPDATA%\OverFieldLauncher\local-server`，已有区服请沿用原数据目录和数据库。

## 开发

[构建和测试](docs/DEVELOPMENT.md) · [受管 Mod 开发](compat/managed-relay/README.md) · [原作者项目](https://github.com/jianx14/OverField-Mod) · [区服架构][architecture] · [旧版 WPF r36][r36]

[zip]: https://github.com/YCLiuge/OF_SF_Launcher/releases/download/launcher-cpp-v0.7.19/OFLauncher-0.7.19-Windows-x64.zip
[release]: https://github.com/YCLiuge/OF_SF_Launcher/releases/tag/launcher-cpp-v0.7.19
[sha]: https://github.com/YCLiuge/OF_SF_Launcher/releases/download/launcher-cpp-v0.7.19/OFLauncher-0.7.19-Windows-x64.zip.sha256
[architecture]: https://github.com/YCLiuge/OF_SF/blob/rust_rebuild/docs/architecture.md
[r36]: https://github.com/YCLiuge/OF_SF_Launcher/releases/tag/v1.1.12-r36
