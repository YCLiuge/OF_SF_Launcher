# OF_SF 登陆器

面向 OF PC 1.1.12 的 Windows 10/11 x64 原生 WPF 登陆器，配合 [OF_SF](https://github.com/YCLiuge/OF_SF) 服务端使用。

[最新正式版](https://github.com/YCLiuge/OF_SF_Launcher/releases/latest) · [玩家使用说明](client_tools/PLAYER_PATCH.md) · [统一协议 OF_Contracts](https://github.com/YCLiuge/OF_Contracts)

## 核心特性

- **独立区服账号**：支持注册、登录、图形验证码、角色名实时连服查重（全服唯一）、按区服独立加密记住密码（Windows DPAPI）、在线修改密码，以及新角色首次进图前确认昵称与生日。
- **国服双端兼容（TapTap / B 站 `1.1.12`）与运行环境自动补全**：
  - **MelonLoader 区服直连**：TapTap 与 B 站国服客户端均使用 OF_SF 区服账号进图。升级后自动采用区服直连，内置 MelonLoader 与离线解析组件。
  - **自动补全 .NET 6.0 运行环境**：优先复用已安装的 64 位 `.NET 6.0`。缺少时免管理员补全便携版 `.NET 6.0.36`，并校验微软 SHA-512。带运行时的离线包可直接补全，其他版本会按需下载。也可在设置页提前补全。
  - Steam 国际版（`1.0.9`）因活动、卡池及配置表与国服 `1.1.12` 差异较大，已停止支持并在选中目录时给出提示。
- **零侵入硬链接副本**：支持将登陆器直接放入原游戏目录运行或任意位置指定目录，通过同分区 NTFS 硬链接复用约 25 GiB 原始资源，独立隔离配置与日志，不影响原渠道客户端。
- **联机邀请与断线续连**：局域网可用内网 IP 连接，其他区服可用服主发来的完整联机地址加入。短暂网络波动时支持同角色自动重连。
- **全进度存档继承与一键 Mod 部署**：新账号首次进图前可预览、导入或撤销 v1.5 / v1.9 全进度备份；设置页支持一键在线部署或本地 ZIP 安装 `MelonLoader`、`overfiled-mod` 与 `OF_Contracts` 扩展目录（自动同步当前区服配置），支持导入额外 `.dll`/`.zip` 模块及安全卸载。
- **GitHub 自动更新**：支持启动时自动检查 GitHub Releases 最新正式版并在顶部提示，点击「立即更新」后自动校验 `SHA256SUMS.txt` 并原位升级重启，完整保留已有连接、隔离副本与本地服务器存档（旧版单文件外壳亦具备防降级保护）。
- **一键部署本地服务器（OF_SF）**：顶部「本地开服」入口使用内置服务端与 `OF_SF_Manager` 启动本机区服，支持自动填入本机地址、复制完整联机地址、放行防火墙端口、打开 Web 管理台和备份存档。

## 安装与原位升级

1. **首次使用**：双击单文件 `OF_SF 登陆器.exe`（自动在同级目录释放「OF_SF 登陆器」文件夹并启动），或完整解压便携 ZIP 后运行其中的 `OF_SF 登陆器.exe`。
2. **版本升级**：先关闭游戏与旧版登陆器，将新版单文件 `OF_SF 登陆器.exe` 放到原「OF_SF 登陆器」文件夹的**上一级目录**运行（或将新版 ZIP 覆盖解压至原目录），即可保留已有连接设置与 `Client` 隔离副本。
3. **连接区服**：粘贴服主发来的完整联机地址，或在局域网内直接填写内网 IP（默认端口 `18443`）。按 **F1** 可随时打开内置帮助。

## 从源码构建

环境要求：Windows x64、Python 3.11+、.NET SDK **9.0.306**、.NET Framework 4.8 Developer Pack、`openssl`（回归测试使用），以及已完成 `hydrate.py` 资源准备的 `OF_SF` 仓库。

```powershell
# 打包单文件 EXE 与便携 ZIP
py -3 tools/package_player_patch.py --server-checkout ../OF_SF --artwork "素材目录/poster112_绿荫小憩.png" --output dist/OF_SF-Launcher-1.1.12-Windows-x64.zip

# 运行回归测试
py -3 tools/test_native_launcher_channels.py --server-checkout ../OF_SF
py -3 tools/test_player_mod.py
py -3 tools/test_player_patch.py --server-checkout ../OF_SF --archive dist/OF_SF-Launcher-1.1.12-Windows-x64.zip
```

打包时可加 `--dotnet-runtime <原版 ZIP 路径>` 内置 Windows x64 `.NET 6.0.36` 便携版，安装包约增加 32 MiB。需要自设下载镜像时，可用环境变量 `OF_SF_DOTNET6_MIRROR` 和 `OF_SF_MELONLOADER_MIRROR` 分别指定对应原版 ZIP 的完整 HTTPS 地址。下载或校验失败时会回退官方来源。

### 旧兼容版复现构建（可选）

不含直连模块、沿用公开 `r9` 启动方式的兼容包构建脚本保留在 `tools/`，所有输入均校验 SHA-256 并读取固定 Git 提交，不受 `main` 分支后续更新影响：

```powershell
# 从公开 r9 ZIP 重建 r13-compat.1
py -3 tools/build_compat_help.py --r9-zip OF_SF-Launcher-1.1.12-Windows-x64.zip --server-checkout ../OF_SF --output dist/compat.1

# 从已验收的 r13-compat.2 ZIP 生成含兑换码转发的 r13-compat.3
py -3 tools/build_compat_gateway.py --base-zip OF_SF-Launcher-1.1.12-r13-compat.2-Windows-x64.zip --server-checkout ../OF_SF --output dist/compat.3
```

## 声明

本项目仅供技术学习与交流，使用者须自行承担使用责任。相关游戏素材权利归原权利人所有，如有侵权请联系维护者删除。
