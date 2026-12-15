# OF Launcher（Windows C++ 版）

面向 Windows 10/11 x64 的《开放空间》联机启动器。当前发行版为 **0.7.18**，支持 TapTap 和哔哩哔哩国服 PC 1.1.12。使用区服账号联机，也可用完整便携包在本机开服。

**[下载 0.7.18 完整便携包][zip]** · [发行页][release] · [SHA-256 校验文件][sha] · **[让 AI 帮你安装](docs/AI-INSTALL-WINDOWS.md)**

**0.7.18 更新**　登录前遇到线路拒连或握手超时，会尝试已知的同服备用线路。首页新增[更新与修复](docs/GAME-REPAIR.md)，支持 TapTap 国服 PC 1.1.12。可先看下载量，再确认修复。

## 玩家安装与加入区服

想让 AI 协助安装，可把教程里的整段提示复制给有终端或电脑操作能力的 AI。教程也有 Windows 手动步骤和常见故障排查。

1. 准备能正常打开的游戏本体和房主发来的完整区服邀请。下载完整便携 ZIP 和同名校验文件。在下载目录运行以下 PowerShell 命令，将结果与校验文件核对。

   ```powershell
   Get-FileHash -Algorithm SHA256 -LiteralPath '.\OFLauncher-0.7.18-Windows-x64.zip'
   ```

2. 将 ZIP 完整解压到一个路径较短的新文件夹，运行解压目录里的 **`OFLauncher.exe`**。在启动器里确认或手动选择游戏本体的 **`launcher.exe`**。发现多份安装时，从列表选择自己使用的渠道。
3. 将完整 HTTPS 邀请粘贴到「区服地址或邀请」，保留端口和邀请中已有的 `#ofsf=` 证书指纹。若房主另发了私有 CA，在「游戏设置 → 高级设置 → 区服 CA 证书」选中 `.pem`、`.crt` 或 `.cer` 文件，再用原邀请连接。
4. 没有区服账号时点「注册账号」。在启动器里填写该区服的账号和密码，点「登录并启动」。首次会在游戏所在磁盘卷准备独立联机缓存，并通过硬链接复用原版资源。进入角色选择或场景后，即可开始游玩。

HTTPS 省略端口时默认 `18443`。房主明确开放局域网 HTTP 时，可用 `http://192.168.1.20:18881`，默认端口为 `18881`。首页「连接帮助」可离线查看地址、证书和客户端选项，游戏设置中也可按 F1。

已有兼容玩家包可用「关联玩家包…」选择 `player-settings.json` 或包内 `Client\launcher.exe`。原生联机分支可选择 `of-launch.json`。单独下载的 `OFLauncher.exe` 可配合已有玩家包使用，首次用原版本体请下载完整 ZIP。

## Mod 和角色排查

| 现象 | 处理方法 |
| --- | --- |
| `Mods` 中只有两个 DLL | `OFChannelLogin.dll` 负责登录，`OFRetailRoute.dll` 负责区服路由。请保留两者。`stock-client/loader/Mods` 是安装模板，受管 Mod 在独立运行目录加载。 |
| 受管功能没出现 | 在「游戏设置」勾选「启用受管 Mod」并保存。重新登录，查看「启动日志」中的模式。进入公共频道后按左 Alt+9，输入 `ofsf status` 查看连接。 |
| 少了部分还原角色 | 先比对区服和 UID。日志显示「已切回原版清单」时，把完整 ZIP 解压到新目录，重新选择原游戏本体。「使用本机清单」表示当前渠道、补丁或自定义清单没有匹配随包资源。 |
| 进度像新号 | 先核对原区服和账号，保留原存档及备份。请记录原 UID 和本次 UID，交给服主核对。 |

手动安装的 Mod 与受管 Mod 使用不同目录。在受管目录中修改签名清单列出的文件，下次启动会按区服版本恢复。个人插件请通过普通模式管理。

## 查看启动日志

从 0.7.16 起，点击首页底部的「启动日志」即可查看最近一次启动。启动过程中也能打开，窗口会自动更新。下次点击「登录并启动」会替换记录。需要保留时，先点「复制日志」或「另存为…」。

| 最后看到的阶段或提示 | 可以做什么 |
| --- | --- |
| 连接区服失败，Windows 错误 12029 | 此时还没提交账号。检查网络、地址和端口，使用房主发来的完整邀请。旧版可换同服线路或更新启动器。 |
| 验证账号 | 核对区服、账号和验证码。若提示证书有误，先向房主确认邀请。 |
| 准备客户端或网关 | 检查所选游戏目录是否完整，退出重复打开的游戏和启动器。 |
| 等待游戏请求联机配置 | 确认原版游戏能正常打开，再用完整便携包重新选择原版客户端。 |
| 游戏内卡在「检查资源数据」 | 先看「启动日志」里的资源检查结果。即使启动时显示已修复，游戏运行中首次发现其他资源缺失或损坏时，日志也会更新。请退出游戏，TapTap 国服 1.1.12 可用「更新与修复 → 完整修复」。其他渠道用原平台修复。 |
| 已交接给游戏 | 后续进服由游戏处理。若仍卡住，可向维护者补充游戏内最后一条提示和复现步骤。 |

使用带匹配指纹的镇江、宁波、湖北或枣庄主线路邀请时，启动器先试所选入口。连接失败会在提交账号前尝试同服备用线路，切线结果写入启动日志。自建区服、局域网、自定义 CA 和不含指纹的地址只连接原入口。已进游戏的连接中断后，请重新登录。

日志只记录时间、启动器版本、接入方式、阶段、结果及资源统计等固定信息。查看、复制和保存使用同一份脱敏内容，不包含账号、密码、票据、区服地址或本机路径。不要附上原始游戏日志、完整邀请或含个人信息的截图。更多步骤可在「连接帮助」中选择「启动日志与排障」。

## 玩家常用功能

- **更新启动器**。右下角版本号可检查更新，「有更新」可下载并重启，只替换启动器 EXE。升级到 0.7.18 请从本页下载完整便携 ZIP。[0.7.18 发行说明][release]
- **安装或替换 Mod**。退出游戏后，在「游戏设置」用「导入文件…」或「替换文件…」选择 `mod.dll`、`OverField.PrivateServer.dll` 并保存。便携包自带插件时可勾选安装。原版实例的 Mod 安装在独立联机客户端里。[OverField Mod 作者仓库](https://github.com/jianx14/OverField-Mod)
- **使用区服受管 Mod**。选择原版客户端，在「游戏设置」勾选「启用受管 Mod」并点「保存」。用启动器重新「登录并启动」，即可自动同步和验签。「同步区服 Mod 文件…」只预下载文件。从第三代起，角色进入公共频道后自动连接，点右侧「表情」或按左 Alt+8 打开面板。左 Alt+9 打开控制台，输入 `ofsf status` 查看状态。
- **导入个人存档**。在登录页填写区服与账号，点「导入存档」，选择备份 ZIP、`snapshot.json` 或导出目录。预览并确认角色后再导入。成功导入后可按区服规则撤销，导入上限由目标区服入口决定。

## 第六代受管 Mod

**更新**　PC 勾选「启用受管 Mod」并重启游戏。安卓共看功能随完整分包更新，单独同步表情只会更新 15 张图片。

| 入口 | PC | 安卓 Mod 模式 |
|---|---|---|
| 象棋、画板和猜画 | 左 Alt+6 | MOD → 联机象棋或联机画板 |
| B 站共看 | 左 Alt+7 | MOD → 共看屏幕 |
| 表情 | 左 Alt+8 | MOD → 聊天表情 |

**一起看视频**

1. 两人用不同角色进入同一区服、同一频道，走到同一处空地。双方点「加入共看」。
2. 一人面向空地，点「在身前创建屏幕」。看到青色边框就能调整大小。房主可放大、缩小或输入 0.1 至 100 米，复位恢复 4 米。
3. 房主填 BV 号和分 P，或输入游客可看的直播间号。每台设备单独从 B 站获取媒体，安卓点播等缓存完成后关闭菜单再看。
4. 房主可拖动进度、切集或重播，自动续播默认关闭。每位观众自行调画质、音量和亮度。无声时先看共看音量，再查系统音量和输出设备。
5. 看完后房主点「收起屏幕」。换频道需重新加入。

PC 也可在左 Alt+6 中按需启用家园编辑、性能优化等模块。授权管理员在「公告与版本分发 → 受管 Mod」更新文件。发布权限允许向玩家下发 PC 代码。

## 客户端如何连接

启动器通过 `ACCOUNT` 登录。原版客户端和兼容玩家包由本机桥取票并建立独立的 `GAME` 连接，支持 OF-SF 协议的原生客户端可持票直连。断线后会先尝试在当前线路续接，手动换线时使用房主公布的另一条完整邀请。 [区服架构与协议][architecture] · [旧版 WPF r36][r36]

## 房主本地开服

1. 使用完整便携包。在「本地开服」点击「启动本地服」，启动器会使用随包的 Rust 服务端和 PostgreSQL。第一次建立区服数据和管理账号，后续启动沿用这些数据。游戏默认通过局域网 IPv4 的 `18443` 端口提供 HTTPS 入口。
2. 服务就绪后，自己点「加入本机服」，或点「复制邀请」发给同一局域网的玩家。「打开管理台」会打开本机管理网页。内置数据库时，管理账号为 `root`，初始密码可从「更多操作」复制，防火墙放行也在该菜单。管理台和内置数据库仅监听本机回环地址。
3. 关闭启动器后区服继续运行，再次打开即可管理原会话。点击「停止服务」会保存并关闭区服与专用数据库。运行数据、证书和日志位于 `%LOCALAPPDATA%\OverFieldLauncher\local-server`。

「开服设置」可选择自备 Rust 服务端、监听地址、端口和已有 PostgreSQL。原有外部数据库请沿用原连接串或 `OFSF_DATABASE_URL`。手动输入的连接串仅在当前启动器会话使用。自备管理库可设置 `OFSF_OPERATOR_DATABASE_URL`。公网接入和服务端部署见[区服架构与协议][architecture]。

## 开发与发布

构建需要 Visual Studio 2022 C++ x64 工具、Windows SDK 10.0.22621.0 和 .NET Framework 4.8 SDK。测试与打包使用 Python 3.11 或更高版本。

```powershell
.\build.ps1
.\build.ps1 -TestHooks
python -B tests\resource_overlay.py
python -B tests\verify.py --runs 30
```

发行构建输出到 `artifacts\Release`，测试构建输出到 `artifacts\Release-test`。[验证套件](tests/verify.py)支持用 `--openssl` 检查 TLS 和指纹，用 `--gateway-kit`、`--host-kit`、`--pg-bin`、`--protocol-kit` 联测玩家网关、Rust 主服、PostgreSQL 和原生协议。[签名同步](tests/mod_content_sync.py)、[缓存修复](tests/managed_cache_repair.py)和[失败选择](tests/managed_fallback.py)需要 Python `cryptography`、测试构建和 OpenSSL。

用 `--gateway-kit` 指定 0.7.18 包内的 `OverField-Server` 时，验证套件还会用随包网关在内存中重放登录和重连。验证本地房主升级时，可为 [本机开服测试](tests/private_host.py) 指定 `--exe` 测试版启动器、`--kit` 旧包的 `host` 和 `--upgrade-kit` 新包的 `host`。测试在回环地址创建临时区服，在旧版注册模拟账号，停服后用新版重启同一份测试库，检查游戏和管理台登录。

[本机状态测试](tests/host_status.py) 支持正式版和测试版。传入 `--exe` 和 `--kit` 后，测试只在临时目录读取模拟区服状态，不会启动数据库或区服。默认以临时目录作为启动器工作目录，可用 `--exe-cwd` 切换到 EXE 所在目录。加上 `--diagnostics` 可核对 PowerShell 脚本、启动参数和工作目录，记录耗时及退出码，此项需要 Python 的 `psutil`。

仅更新启动器时，用 [补丁打包工具](tools/repack_portable.py) 从已核验的原始 ZIP 生成新包。下面的命令以当前目录下的 0.7.17 公开发行包为输入，保留所有随包组件。工具会核对原包摘要和正式版 EXE 标记，逐项复读生成的 ZIP，并在旁边写入 SHA-256 文件。

```powershell
python -B tools\repack_portable.py `
  --base .\OFLauncher-0.7.17-Windows-x64.zip `
  --base-sha256 27de5af233c6d6b8c525558802780bcc15bb23861f3f55f9508907d1c43cae66 `
  --launcher artifacts\Release\OFLauncher.exe `
  --output-dir artifacts\release-0.7.18\portable
```

若还要更新本地房主用的主服，追加 `--game-server` 指向已验证的 `of-game-server.exe`，并用 `--server-sha256` 传入该文件的 SHA-256。工具会一并更新 `host/SHA256SUMS` 和 `host/RUNTIME-SOURCES.txt`。

用 [`tools/package_portable.py`](tools/package_portable.py) 生成完整便携包。输入为发行 EXE、Rust 服务端 ZIP、EDB PostgreSQL 17 Windows x64 二进制 ZIP 和 `Microsoft.VC143.CRT`。原版接入还需用 `--player-zip` 配入玩家兼容组件、用 `--dotnet-zip` 配入 Microsoft .NET 6.0.36 x64 运行时 ZIP，打包机构建接入模块需要 .NET SDK。

`--stock-zip` 可指定原版离线组件来源，`--resource-view` 添加与原版清单匹配的资源视图，`--interop-seed` 预置本次发行工具链生成的互操作组件，`--overfield-mod` 随包提供 Mod。参数格式见命令帮助。

```powershell
python tools\package_portable.py --help
```

签名构建用 `.\build.ps1 -SigningThumbprint` 指定当前用户证书存储中受信任的代码签名证书。便携包旁生成同名 `.sha256` 文件。发布自更新时，先签名 EXE，再生成清单，上传 EXE 后发布清单。[Microsoft SignTool 文档](https://learn.microsoft.com/en-us/windows/win32/seccrypto/using-signtool-to-sign-a-file)

```powershell
python tools\make_update.py artifacts\Release\OFLauncher.exe --output artifacts\Release\of-launcher-win-x64-v2.json
```

C++ 自更新从 `launcher-cpp-stable` 读取 `of-launcher-win-x64-v2.json`，支持四段版本号。0.7.12 及更早版本升级到四段版本时请用完整包。分支可用 `OF_LAUNCHER_UPDATE_FEED` 指定自己的 HTTPS 清单或本地清单绝对路径。已签名的 EXE 要求更新通过 Windows 信任验证且沿用相同签名密钥，换密钥时请用完整包。

[zip]: https://github.com/YCLiuge/OF_SF_Launcher/releases/download/launcher-cpp-v0.7.18/OFLauncher-0.7.18-Windows-x64.zip
[release]: https://github.com/YCLiuge/OF_SF_Launcher/releases/tag/launcher-cpp-v0.7.18
[sha]: https://github.com/YCLiuge/OF_SF_Launcher/releases/download/launcher-cpp-v0.7.18/OFLauncher-0.7.18-Windows-x64.zip.sha256
[architecture]: https://github.com/YCLiuge/OF_SF/blob/rust_rebuild/docs/architecture.md
[r36]: https://github.com/YCLiuge/OF_SF_Launcher/releases/tag/v1.1.12-r36
