# OF Launcher 0.7.14

Windows x64 原生启动器。双击 `OFLauncher.exe` 即可打开。主界面内嵌游戏插画《绿荫小憩》。

第一次安装可以把教程里的整段提示复制给有电脑操作能力的 AI，也可以按 Windows 手动步骤安装。[让 AI 帮你安装 OF Launcher](docs/AI-INSTALL-WINDOWS.md)

## 连接服务器

把房主分享的完整 HTTPS 邀请粘贴到「区服地址或邀请」，包括 `#ofsf=` 和后面的证书指纹。也可直接粘贴聊天中复制的 `[链接](链接)` 或带外层引号的写法。填写邀请中的端口，只填域名或 IP 时默认使用 18443。

房主另发了私有 CA 时，在「游戏设置 → 高级设置 → 区服 CA 证书」选择对应的 `.pem`、`.crt` 或 `.cer` 文件，再用原 HTTPS 地址连接。

局域网区服开放明文 HTTP 登录时，可填写 `http://192.168.1.20:18881`。省略端口时使用 18881。通过启动器开启的本地服使用 HTTPS，请让房主复制完整邀请。

填写该区服的账号和密码。点击「注册账号」后，输入的账号会在停顿或离开输入框时向当前区服查重。需要验证码的区服会先显示验证，再给出占用结果。勾选「记住密码」会把凭据保存在本机 Windows 凭据管理器中，并按区服及信任设置区分。

首次启动优先识别游戏本体的 `launcher.exe`。启动器会查找附近的游戏、Windows 安装记录和常见的 TapTap 安装目录。只发现一份原版时自动选中，发现多份时可从下拉列表选择。也可点「选择…」手动选择原版入口、分支的 `of-launch.json` 或旧玩家包里的 `player-settings.json`。

也可以把完整便携包解压到游戏根目录。在同一目录里保留游戏的 `launcher.exe`，双击 `OFLauncher.exe` 打开联机启动器。已经使用 MelonLoader 的游戏目录也支持这种放置方式。

完整便携包支持直接选择 TapTap 或哔哩哔哩国服 PC 1.1.12 的原版 `launcher.exe`。点「登录并启动」后，首次启动会在游戏所在磁盘卷生成联机缓存，通过硬链接复用原版资源。进度条会显示客户端准备阶段。之后沿用缓存，缓存路径过长时，启动器会为旧版游戏建立较短的入口。换区服或调整自动端口时在启动进程中传入最新地址。哔哩哔哩客户端首次准备会生成 `winmm.dll` 联机代理（与 `version.dll` 同源）；TapTap 客户端不生成，不需要再手工运行修复脚本。

配置目录和游戏分在不同本机磁盘时，短入口可以跨盘指向游戏。Windows 拒绝跨盘联接时，启动器会继续寻找可用的同盘入口。

原版客户端可在「游戏设置」勾选「跳过界面新手引导」，重进游戏后生效。设置按客户端保存，默认保留引导。开场剧情、任务和奖励依照区服进度进行。

兼容网关在启动游戏前统一准备派发、更新配置和资源清单。活动缓存不完整时，可从游戏自带的完整清单继续启动。v0.7.12 便携包内置 TapTap 1.1.12 末版的隐藏角色资源视图，只有安装清单与该视图对应时才启用。其他原版或自定义资源包沿用自己的清单和游戏文件。

已有联机玩家包也可使用。只下载了启动器 EXE 时，可以点「关联玩家包…」选择已有配置，或解压完整便携包来启动原版游戏。

使用完整便携包时，已有配置可沿用旧玩家包记录的原版路径，重新从本体准备联机客户端。配置保存原版入口，启动时使用独立缓存。只保留了旧玩家包的玩家可以继续手动选择该包，也可用 `player-package.json` 的 `home` 指向它做后备发现。

Windows 保留或占用玩家包端口时，启动器会在登录的第 3 步为受管玩家包分配可用的本机端口，并通过玩家包自带的工具同步连接地址。仅在派发端口需要更换时更新游戏的连接配置。手动设定的端口会按原值使用。

游戏退出时，本机兼容网关会自动关闭。重新登录时，启动器会等待同一客户端的旧网关释放端口，并请求没有游戏在用的旧网关正常退出。

首页右上角的「连接帮助」可离线查看邀请格式、客户端选择和高级参数。「设置…」默认只显示游戏名称与文件位置；点击「高级设置」可以调整接入方式、端口、证书或运行时。在设置页点「连接帮助」或按 F1，会跳到相关主题。

| 客户端接入方式 | 所需配置 |
|---|---|
| 原生 TLS 分支 | 分支需支持 OF-SF/1 GAME，从启动环境读取 `OF_SF_REALM`、`OF_SF_SLOT` 和一次性 `OF_SF_TICKET`。可能同时收到 `OF_SF_RESUME`、`OF_SF_CERT_SHA256` 或 `OF_SF_CA`。 |
| 原版兼容 · TapTap / 哔哩哔哩 | 使用完整便携包启动原版游戏，或选择已配置联机的玩家包。原版缓存和运行组件都在本机准备。 |

启动器直接使用所选 EXE、工作目录和参数，支持保留 Mod 的客户端。已有配置沿用 `%LOCALAPPDATA%\OverFieldLauncher\instances.json`。

### 安装或更新 Mod

退出游戏后打开「设置…」，点「导入文件…」。可选 `mod.dll`、`OverField.PrivateServer.dll` 中任意一个，也可同时选择。保存时安装到所选客户端的 `Mods` 目录。使用完整便携包和原版游戏时，首次安装会先准备独立的联机客户端。

安装后点「替换文件…」，选新版 DLL 并保存。每个插件保留自己的开关状态。也可以退出游戏后手动替换 `Mods` 里的同名文件，停用时使用相同的 `.oflauncher-disabled` 文件名。插件配置与其他 Mod 可以继续使用。「私服插件」支持识别启动器的区服启动标记，兼容网关仍负责登录和派发。

便携包自带 OverField Mod 或私服插件时，首次勾选对应开关即可离线安装。启动器会沿用已安装或已停用的版本，自定义更新仍可通过「替换文件…」导入。旧包仍可下载已适配的作者版或导入旧版 `mod.zip`，旧版 ZIP 可补装 `Chat.Client.dll`。 [OverField Mod 作者仓库](https://github.com/jianx14/OverField-Mod)

## 导入个人存档

填写区服地址和账号密码，点「导入存档」。无需选择游戏或进入角色。窗口会显示目标区服和角色。

1. 选择个人备份 ZIP、OF-capture 报文备份 ZIP、`snapshot.json` 或导出结果目录。启动器使用已有客户端配置或旁边的 `OverField-Server` 读取备份，也可在预览时指定该组件。
2. 点「预览存档」。启动器在本地提取可继承的角色资料和进度，将这些字段发给区服计算预览。根据区服返回的可用选项选择 UID 和昵称。
3. 核对后点「确认导入」。符合区服撤销条件时，可在此窗口点「撤销上次导入」。完整继承、补录和撤销的可用范围由目标角色当前进度决定。

新版支持 128 MiB 备份 ZIP、64 MiB 解压快照和 8 MiB 区服预览请求。进度上限包括 24,000 件装备、32,000 种堆叠物品和 6,000 条任务。大存档需要区服同步更新 Rust 服务端。

## 本地开服

解压完整便携包，打开 `OFLauncher.exe`，在「本地开服」点「启动本地服」。启动器使用包内 `host` 的 Rust 服务端和 PostgreSQL。第一次启动会建立本机数据库和管理账号，后续启动沿用这个区服。游戏默认使用可用的局域网 IPv4 和 18443 端口。

服务就绪后，点「加入本机服」回到登录页，或点「复制邀请」把地址发给同一局域网的朋友。点「打开管理台」会在默认浏览器打开本机管理网页。使用内置数据库时，账号为 `root`，初始密码可在「更多操作」中复制。局域网需要 Windows 防火墙放行时，也可在此菜单设置。管理台和内置数据库仅监听本机回环地址。

关闭启动器后区服继续运行。重新打开「本地开服」可接管原来的会话。点「停止服务」会保存并关闭区服及其专用数据库。运行数据、证书和日志位于 `%LOCALAPPDATA%\OverFieldLauncher\local-server`，与程序包分开存放。

「开服设置」可选择其他 Rust 服务端、指定监听地址和端口，或接入已有的 PostgreSQL。原先使用外部数据库的区服需要沿用原连接串或 `OFSF_DATABASE_URL`。手动输入的数据库连接串仅在当前启动器会话中使用。自备管理库可通过 `OFSF_OPERATOR_DATABASE_URL` 配置。

## 启动器更新

主窗口右下角显示当前版本。打开启动器后会在后台检查更新，找到新版时显示「有更新」。点击可下载新版并重启，点击普通版本号可手动检查。更新范围为 `OFLauncher.exe`；游戏、Mod、存档及服务端组件各自独立。

0.7.14 请使用完整便携 ZIP 升级。启动器会检查本机派发的版本和资源清单地址。原版联机缓存的清单中断或损坏时，会尝试从同构建号的原版安装读取完整清单及所需资源。

在「游戏设置」点「同步区服 Mod 文件…」可下载该区服发布的签名文件。启动器验证区服目录、发布签名和文件摘要，并保存到启动器数据目录的 `mod-content`。下载中断后可以再次同步，已核对的文件会复用。

选用原版客户端时，可勾选「启用受管 Mod」。下次联机时启动器核对区服发布，为兼容宿主创建按发布代隔离的运行目录。此前已确认的完整发布代可在下载暂时失败时继续使用。无法取得可用受管发布时，启动器会显示原因并启动普通客户端。自装 Mod 仍可通过游戏设置中的原有入口管理。

区服启用受管角色功能后，进游戏按 `Alt+9`，从菜单选择绑定或取消绑定。绑定由启动器通过同一区服的登录会话提交，游戏内 Mod 只接收本次角色使用的短期能力票。已签名的发布可以附带 `Resources/` 下的媒体及数据，由该发布的 Mod 使用。

区服目录可通过 `modContent.sameOrigin` 复用玩家当前所选的 HTTPS 线路。选配实时地址可用 `modContent.sessionSameOrigin` 和 `modContent.module` 指向同一线路的 `/mod/v1/session`，同源时受管宿主使用已验证的区服证书信任。

从 0.7.12.1 开始，C++ 版默认从 `YCLiuge/OF_SF_Launcher` 的 `launcher-cpp-stable` 标签读取支持四段版本号的 `of-launcher-win-x64-v2.json`。从 0.7.12 或更早版本升级到四段版本时，请使用完整发行包。分支可通过本机环境变量 `OF_LAUNCHER_UPDATE_FEED` 指定自己的 HTTPS 清单或本地清单绝对路径。

已签名的启动器接受通过 Windows 信任验证、且与当前版本使用同一签名密钥的更新。发布者换用新密钥时，通过完整发行包安装新版本。正式发布时先完成签名，再生成对应的更新清单。上传可执行文件后发布清单。

```powershell
python tools\make_update.py artifacts\Release\OFLauncher.exe --output artifacts\Release\of-launcher-win-x64-v2.json
```

## 发行校验

使用当前用户证书存储里的受信任代码签名证书构建时，在 `build.ps1` 传入 `-SigningThumbprint`。构建脚本使用 SignTool 签名、加盖时间戳并验证签名。便携包旁生成同名 `.sha256` 文件，可以用 `Get-FileHash -Algorithm SHA256` 核对。 [Microsoft Authenticode 签名指南](https://learn.microsoft.com/en-us/windows/win32/seccrypto/using-signtool-to-sign-a-file)

收到 Defender 报警时，从 Windows 安全中心的保护历史记录获取检测名称和受影响文件路径，并记录对应的发行版本。维护者可按该文件及其 SHA-256 向 Microsoft 申请复核。 [Microsoft 文件分析](https://www.microsoft.com/en-us/wdsi/filesubmission)

## 代码结构

`main.cpp` 负责启动参数、配置锁及 Windows 初始化。`home.cpp` 管理主窗口和消息循环，`home_account.cpp`、`home_host.cpp` 和 `home_updates.cpp` 分别管理连接、本地开服及更新交互。`updater.cpp` 处理发布清单、下载和替换交接。`registration.cpp` 管理注册表单与查重请求，`theme.cpp` 集中处理原生控件外观与键盘焦点。

账号查重、认证和凭据存储在 `accounts.cpp`，区服传输与游戏交接在 `online.cpp`，本地主服生命周期在 `host.cpp`，个人存档流程在 `save.cpp`。执行层通过 `launch_progress.h` 的阶段回调通知界面。增加启动步骤时，同时更新阶段定义、操作发生处和对应的顺序断言。

## 构建与验证

使用 Visual Studio 2022 C++ x64 工具、Windows SDK 10.0.22621.0 和 .NET Framework 4.8 SDK 构建。游戏设置通过 Windows 元数据接口识别 Mod，读取时无需运行 DLL。

```powershell
.\build.ps1
.\build.ps1 -TestHooks
python -B tests\verify.py --runs 30
```

`-TestHooks` 将测试构建放在 `artifacts\Release-test`。发行构建默认放在 `artifacts\Release`，便携打包和更新清单工具会检查发行构建标记。

完整便携包由 `tools/package_portable.py` 生成。输入为启动器 EXE、Rust 服务端发行 ZIP、EDB PostgreSQL 17 Windows x64 二进制 ZIP 和 Visual C++ x64 再发行目录 `Microsoft.VC143.CRT`。`--player-zip` 提供兼容网关，`--dotnet-zip` 指向 Microsoft 的 x64 .NET 6.0.36 运行时 ZIP。原版离线组件默认来自 `--player-zip`，也可用 `--stock-zip` 指定 OF_SF_Launcher 发行 ZIP。`--resource-view RECIPE_INDEX ORIGINAL_MANIFEST` 可重复指定，为不同原版添加由 Rust 配方生成的资源视图。打包机构建区服地址模块需要 .NET SDK。下面的命令使用解压在 `artifacts\Release-0.7.12` 的完整包。

发布者可重复指定 `--interop-seed PREPARED_CLIENT`，为不同原版构建随包提供已生成的互操作组件。请使用由本次发行工具链刚完成联机准备的 `Client` 缓存目录。匹配的包体首次启动会直接安装这些组件，其余包体继续在本机生成。

传入 `--overfield-mod DIRECTORY` 可随包携带目录中的 `mod.dll`、`OverField.PrivateServer.dll` 和可选的 `Chat.Client.dll`。目录里至少要有前两个 Mod 中的一份。玩家勾选相应 Mod 并保存后，启动器会从包内安装。

```powershell
python -B tests\client_defaults.py artifacts\Release-test\OFLauncher.exe
python -B tests\channel_proxy.py artifacts\Release-test\OFLauncher.exe
python -B tests\mod_files.py artifacts\Release-test\OFLauncher.exe Temporary
python -B tests\portable_host_ui.py artifacts\Release-0.7.12\OFLauncher.exe
python -B tests\private_host.py --exe artifacts\Release-test\OFLauncher.exe --kit artifacts\Release-0.7.12\host
python -B tests\updater.py artifacts\Release-0.7.12\OFLauncher.exe
```

`--openssl` 检查 TLS 和证书指纹。`--gateway-kit` 指向已有玩家兼容包。联测时 `--host-kit` 指向 Rust 主服，`--pg-bin` 指向含 initdb 和 pg_ctl 的 PostgreSQL bin 目录，`--protocol-kit` 指向含协议测试客户端的原服开发目录。套件在临时目录创建独立数据库，验证开服、原生游戏报文、账号和存档流程。

安装 Python 的 `cryptography` 后，可用 `tests/mod_content_sync.py --exe <测试构建> --openssl <OpenSSL.exe>` 对环回发布端验证签名、摘要、失败重试和发布顺序。
