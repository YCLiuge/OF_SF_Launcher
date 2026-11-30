# OF_SF 登陆器

Windows 10/11 x64 原生 WPF 登陆器。使用已安装的 TapTap PC 1.1.12，通过独立账号连接服主的区服。已实测国服 11 月 7 日、11 月 25 日两个批次的资源。

[稳定版下载](https://github.com/YCLiuge/OF_SF_Launcher/releases/latest) · [r13 兼容版（预发行）](https://github.com/YCLiuge/OF_SF_Launcher/releases/tag/v1.1.12-r13-compat.1)

选择服主指定的玩家包。两个发行页都提供 Windows x64 单文件 EXE、便携 ZIP 和 `SHA256SUMS.txt`。配套 r13 区服支持新玩家在教程前设置队长名称和生日：登陆器在首次进游戏前弹出「首次角色资料」，可点「稍后填写」，下次登录继续。注册会核对区服返回的角色名，并提示已注册的账号。

输入服务器地址后，登陆器会在停顿 0.8 秒后验证区服并显示响应时间（含 TLS 握手）。手动「设置 → 连接与证书 → 测试区服连接」还能检查统一协议目录。旧版区服仍可登录。[OF_Contracts](https://github.com/YCLiuge/OF_Contracts)

「设置 → Mod 扩展」可为私服游戏副本安装上游宿主和独立区服目录，提供在线下载和本地 ZIP 两种方式。上游持续独立维护。首次使用需要在副本中安装 MelonLoader。[安装步骤](client_tools/PLAYER_PATCH.md#mod-扩展) · [上游项目](https://github.com/jianx14/overfiled-mod)

在「设置 → 游戏显示模式」中提供「跟随游戏设置」「无边框全屏」和 1280 × 720 窗口模式，保存后下次启动生效。遇到全屏黑屏时可选择窗口模式恢复。设置页的「检查客户端版本」可以离线核对渠道和版本。

## 开始游玩

首次热更后若提示登录已过期，退出游戏，在登陆器重新登录。r13 兼容版可在登陆器按 F1 打开使用帮助，按 Esc 返回。

下载单文件 EXE 后双击运行，首次启动会在旁边建立「OF_SF 登陆器」文件夹。选择 ZIP 的玩家请先完整解压，再运行里面的 `OF_SF 登陆器.exe`。**升级时关闭游戏和登陆器，把新单文件 EXE 放到原「OF_SF 登陆器」文件夹的上一级运行，或把 ZIP 完整解压覆盖到原文件夹。** 两种方式都会沿用已有连接、设置与 `Client`。填写服主提供的 IP、域名或 HTTPS 地址，可指定端口，默认 **18443**。

单独放在每版的新目录会建立另一份工作区。首次准备时，大型出厂资源包通过同盘 NTFS 硬链接共享，程序、区服配置和可写缓存独立占用空间。资源管理器把共享包的大小计入每个文件夹。

已有账号选择「登录」，新玩家点「注册」。「检查账号」通过区服的图片验证码后提示下一步。设置中可以选择游戏安装目录、渠道启动器目录或 TapTap、Steam 游戏库。登陆器会核对清单及程序指纹。已核对 B站国服 1.1.12.0、Steam 国际版 Build 26178963 的发行文件及各自 SDK。TapTap 国服已验证进图；B站及 Steam 的区服登录仍待验证。游戏内出现的 NEKOTAN 或渠道登录窗由发行方客户端管理。区服账号仅在 OF_SF 登陆器输入。[发行方 PC 登录说明](https://www.taptap.cn/moment/656591245195346144)

系统信任的证书直接验证。系统根证书尚未更新时，登陆器也可验证链至 Sectigo R46 的公开 TLS 证书，原来保存的连接和私有 CA 可以沿用。首次遇到私有证书时，请通过另一渠道与服主核对完整 SHA-256 指纹，再输入末 8 位确认。[Sectigo 公有根证书](https://www.sectigo.com/faqs/detail/Sectigo-Public-Intermediates-and-Roots)

有全进度备份的玩家，请在首次进入游戏前点「继承已有存档」，预览 UID、角色名和可恢复内容，再确认。备份中可核实的个人签名也可恢复。区服副本和原游戏各自保存设置。[玩家指南](client_tools/PLAYER_PATCH.md)

## 从 main 构建

需要 Windows x64、Python 3.11+、.NET SDK **9.0.306**、.NET Framework 4.8 Developer Pack，以及配套服务端仓库中的运行时和国服资源。使用本地提供的 `poster112_绿荫小憩.png`，构建脚本会核验原画摘要。服务端资源和依赖的导入步骤见 [OF_SF 构建文档](https://github.com/YCLiuge/OF_SF/blob/main/tools/BUILD.md)。

此处命令用于 main 的完整构建，原构建记录使用 [OF_SF 965d5be](https://github.com/YCLiuge/OF_SF/commit/965d5be0140cc630fa952df58953e29aa40d60d8)。r13 兼容玩家包的构建器见下文[兼容版玩家包](#兼容版玩家包)。

```powershell
py -3 tools/package_player_patch.py --server-checkout ../OF_SF --artwork "素材目录/poster112_绿荫小憩.png" --output dist/OF_SF-Launcher-1.1.12-Windows-x64.zip
py -3 tools/test_player_mod.py
py -3 tools/test_player_patch.py --server-checkout ../OF_SF --archive dist/OF_SF-Launcher-1.1.12-Windows-x64.zip
```

输出包括单文件 EXE、可移植 ZIP 和各自的 SHA-256。回归需要 `openssl` 可执行文件，使用临时区服、测试账号和合成备份，覆盖证书、注册登录、WPF 控件、存档导入以及原生玩法协议。

### 兼容版玩家包

兼容版沿用公开 r9 的游戏启动方式，不含三渠道直接进图。两个构建器都需要包含历史提交的本仓库和 OF_SF 克隆，并校验输入包的 SHA-256，输出 EXE、ZIP 和 `SHA256SUMS.txt`。

**r13-compat.1。** 下载公开 r9 的 Windows ZIP。构建器复用其中的插画与运行时，登陆器源码和玩家说明取自本仓库标签 `v1.1.12-r13-compat.1`（`5eca387`），服务端模块取自下列固定提交，因此不受 main 后续改动影响。[r9 Windows ZIP](https://github.com/YCLiuge/OF_SF_Launcher/releases/download/v1.1.12-r9/OF_SF-Launcher-1.1.12-Windows-x64.zip) · [账号回执](https://github.com/YCLiuge/OF_SF/blob/469a215270f6960d4104d337fa40e18c57982d56/client_tools/private_account_api.py) · [存档导入窗口](https://github.com/YCLiuge/OF_SF/blob/9944b3d62fa3f7938d6c34f4cf3e4786c59ae92d/client_tools/sources/ImportWindow.cs)

```powershell
py -3 tools/build_compat_help.py --r9-zip OF_SF-Launcher-1.1.12-Windows-x64.zip --server-checkout ../OF_SF --output dist
```

**r13-compat.3（兑换码，可选）。** 玩家在原版游戏「设置 → 兑换码」输入服主提供的区服兑换码，私有礼包通过游戏内邮件发放，升级沿用原工作目录和 `Client`。构建器读取已验收的 r13-compat.2 ZIP 和 OF_SF 提交 `9c223a1b`，只替换玩家网关的兑换码处理和玩家说明。

```powershell
py -3 tools/build_compat_gateway.py --base-zip OF_SF-Launcher-1.1.12-r13-compat.2-Windows-x64.zip --server-checkout ../OF_SF --output dist/compat.3
```

本仓库维护 WPF 玩家界面、连接设置、游戏副本准备和玩家包构建。配套的 [OF_SF](https://github.com/YCLiuge/OF_SF) 提供区服应用、游戏数据和运行时。

本项目仅供技术学习与交流。使用者应遵守有关法律法规，对自身使用行为负责。相关素材的权利归原权利人所有；如有侵权，请联系维护者删除。
