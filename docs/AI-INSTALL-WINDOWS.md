# 让 AI 帮你安装 OF Launcher

适用于 Windows 10/11 x64。你需要 Windows 版《开放空间》本体，以及服主给你的完整区服邀请。TapTap 和哔哩哔哩版都可以。安装联机启动器后，区服里的角色和进度用对应的区服账号登录。

## 先准备两样东西

1. **游戏本体**。从原来使用的 TapTap 或哔哩哔哩客户端安装，确认本体能打开。找不到目录时，在游戏平台里打开游戏安装位置。游戏本体入口叫 **launcher.exe**。
2. **区服邀请**。向服主要完整的 HTTPS 邀请。地址可能带端口，也可能有 #ofsf= 和后面的证书指纹。请复制整条。服主单独提供了 CA 证书时，先把证书存到本机。区服账号密码由你在启动器里输入。

安装包从项目的 GitHub 发行页获取。找到发行物里的 **OFLauncher-0.7.14-Windows-x64.zip**，以及同名的 **.zip.sha256**。完整 ZIP 带原版联机所需的兼容组件。项目的源码归档和单独的 EXE 用途不同。[发行页](https://github.com/YCLiuge/OF_SF_Launcher/releases/tag/launcher-cpp-v0.7.14) · [完整 ZIP](https://github.com/YCLiuge/OF_SF_Launcher/releases/download/launcher-cpp-v0.7.14/OFLauncher-0.7.14-Windows-x64.zip) · [校验文件](https://github.com/YCLiuge/OF_SF_Launcher/releases/download/launcher-cpp-v0.7.14/OFLauncher-0.7.14-Windows-x64.zip.sha256)

## 把下面整段发给 AI

使用有终端或电脑操作能力的 AI。如果它只能聊天，把它给出的步骤照做。你也可以把已经下载的 ZIP 和校验文件的路径发给它。

~~~text
请帮我在这台 Windows 10/11 x64 电脑安装开放空间的 OF Launcher 0.7.14，并用我的游戏本体加入已有区服。我是电脑新手，请把需要我亲手操作的每一步说成“打开什么、点哪里、看到什么算成功”。

公开发行页：
https://github.com/YCLiuge/OF_SF_Launcher/releases/tag/launcher-cpp-v0.7.14

完整便携包：
https://github.com/YCLiuge/OF_SF_Launcher/releases/download/launcher-cpp-v0.7.14/OFLauncher-0.7.14-Windows-x64.zip

官方 SHA-256 文本：
https://github.com/YCLiuge/OF_SF_Launcher/releases/download/launcher-cpp-v0.7.14/OFLauncher-0.7.14-Windows-x64.zip.sha256

预期 SHA-256：
e0c05a5c34ff60e55996d1e54a04cdbc3607041c3389c43f51e5abf355e004fb

1. 先找我之前下载的 ZIP 和对应校验文本。缺少时，从以上地址下载到“下载”文件夹。文件名须为 OFLauncher-0.7.14-Windows-x64.zip。下载受限时，给我官方链接，让我用浏览器下载后告诉你路径。
2. 用 Get-FileHash -Algorithm SHA256 -LiteralPath <ZIP的实际路径> 计算摘要。核对下载的校验文本以及上面的预期值。比对时可忽略大小写。如果不一致，停止解压和运行，报告实际摘要并重新下载一次。仍不一致就停下来问我。
3. 完整解压到一个新的短路径。优先使用我有写权限且空间足够的位置，比如 D:\OFLauncher\0.7.14 或我的用户目录下 OFLauncher\0.7.14。如果候选目录已有文件，使用另一个新目录。保留我以前的版本、游戏本体、存档、配置和 Mod。告诉我最后用的是哪个目录。确保 OFLauncher.exe、OverField-Server、host、stock-client 位于同一解压根目录。
4. 通过 TapTap/哔哩哔哩的安装位置或我提供的目录定位游戏本体 launcher.exe。打开解压目录中的 OFLauncher.exe，进首页选择或确认游戏本体 launcher.exe。如果找到多份，请告诉我各自完整路径，让我选对平台。需要我安装本体时，告诉我打开哪个游戏平台。
5. 在首页「区服地址或邀请」粘贴服主给我的完整 HTTPS 邀请，包括实际端口和证书指纹。若服主另外提供 CA 文件，到「游戏设置 → 高级设置 → 区服 CA 证书」选择已核对来源的文件。证书或指纹不匹配时，让我向服主确认最新地址。保留 Windows 与应用本身的安全设置。
6. 账号和密码由我直接在 Launcher 界面输入。我会自行选择是否记住密码，也会自行处理验证码。你的脚本、聊天、截图或日志里无需出现凭据。首次联机用普通模式。之后如果我需要受管 Mod，再为对应客户端开启「启用受管 Mod」。
7. 我点击「登录并启动」后，观察客户端准备阶段，直到游戏进入角色选择或场景。第一次可能需要几分钟，给正在写入的准备流程时间。若你看不到游戏窗口，留给我手动点验，并记录实际看到的阶段。
8. 完成后告诉我程序入口、游戏本体的完整路径、ZIP 摘要是否匹配、区服是否选线成功以及是否确实进游戏。遇到错误时，提供错误原文、发生阶段及下一项能检查的步骤。
~~~

## 也可以自己点几下安装

1. 在文件资源管理器里找到下载的 ZIP。在该目录空白处右键选择「在终端中打开」，运行下面的命令。把输出的 64 位十六进制值与校验文件核对。

   ~~~powershell
   Get-FileHash -Algorithm SHA256 -LiteralPath '.\OFLauncher-0.7.14-Windows-x64.zip'
   ~~~

2. 右键 ZIP，选「全部解压缩」，指定一个新文件夹。进解压目录，双击 **OFLauncher.exe**。本体 **launcher.exe** 在 TapTap 或哔哩哔哩游戏目录，稍后在联机启动器里选择它。
3. 首页确认游戏路径，粘贴邀请。输入账号密码，点击「登录并启动」。看到角色选择或进入场景，安装就完成了。

## 遇到问题时从这里查

| 看到的现象 | 从哪里检查 |
| --- | --- |
| 找不到游戏本体 | 在 TapTap 或哔哩哔哩点开安装位置，选择有 launcher.exe 和 launcher_Data 的目录里的 launcher.exe。 |
| 看见两个类似的 EXE | 游戏平台目录里的 launcher.exe 是本体。解压目录里的 OFLauncher.exe 是联机启动器。运行后者并在其中选前者。 |
| 文件校验不符或解压报 CRC | 从发行页重新下载对应的完整 ZIP 和校验文件，重新核对摘要。 |
| Windows 或安全软件提示风险 | 记下产品名称和具体文字，先复核下载源与 SHA-256，通过 Windows「保护历史记录」查看原因。如果有文件被隔离，向区服运营者反馈相同版本和提示。 |
| 证书不匹配或区服发现失败 | 向服主核对最新完整邀请、端口及指纹。若另有 CA，从可信渠道确认并在高级设置选择。服主提供多条线路时，按其给出的完整邀请测试。 |
| 游戏提示「配置信息获取失败」 | 确认使用完整 0.7.14。退出游戏，确认原版能打开，再在 Launcher 里重新选中本体并启动一次。问题仍出现时，记录 Launcher 版本、游戏来源、线路、发生时间和配置检查阶段。分享日志前遮掉账号、票据和密码。 |
| 联机可用，想启用 Mod | 在对应原版客户端的「游戏设置」勾选「启用受管 Mod」，再启动。也可以在游戏设置手动同步区服签名文件。 |
| 想当房主，让朋友加入同一个局域网 | 在完整包的「本地开服」点「启动本地服」，就绪后复制邀请给局域网的朋友。自己可以点「加入本机服」。已有本地区服时沿用原来的数据目录和数据库。 |

需要在公网开服时，先确认长期运行服务的电脑和访问范围，再按本地开服的独立流程配置域名或隧道。
