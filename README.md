# OF_SF 登陆器

面向 OF PC 1.1.12 的 Windows 10/11 x64 原生 WPF 登陆器，配合 [OF_SF](https://github.com/YCLiuge/OF_SF) 服务端使用。

[最新正式版](https://github.com/YCLiuge/OF_SF_Launcher/releases/latest) · [玩家使用说明](client_tools/PLAYER_PATCH.md) · [统一协议 OF_Contracts](https://github.com/YCLiuge/OF_Contracts)

## 核心特性

- **独立区服账号**：支持注册、登录、图形验证码、按区服保存账号（DPAPI 加密）、修改密码，以及新角色进图前填写角色名与生日。
- **默认无 Mod 原版启动**：默认不向客户端注入任何加载器或 Mod，直接通过本机回环进程绑定与原版客户端进入区服，兼容中文目录且无需挂载虚拟盘符；需要免官服渠道登录时，可在「设置 → 启动方式」启用三渠道 `OFChannelLogin` 模块，支持 TapTap 国服 1.1.12（11 月 7 日 / 25 日资源）、B 站国服 1.1.12.0、Steam 国际服 Build 26178963。
- **零侵入硬链接副本**：支持将登陆器直接放在原游戏目录内运行或与原游戏同目录设置工作位置，自动在独立子目录内通过同盘 NTFS 硬链接复用约 25 GiB 原始资源，隔离配置与缓存，退出后不影响原渠道游玩官服。
- **TLS 验证与断线续连**：内置 Sectigo R46 根证书，支持私有 CA 或 SHA-256 指纹末 8 位核验；短暂网络波动时支持同角色自动重连。
- **全进度存档继承与 Mod 扩展**：首次进图前可预览、导入或撤销 v1.5 / v1.9 全进度备份；设置页支持一键在线或离线安装 `overfiled-mod` 与 `OF_Contracts` 扩展目录模块。

## 安装与原位升级

1. **首次使用**：双击单文件 `OF_SF 登陆器.exe`（自动在同级生成「OF_SF 登陆器」目录），或完整解压便携 ZIP 后运行其中的 `OF_SF 登陆器.exe`。
2. **版本升级**：关闭游戏与旧登陆器，将新版单文件 `OF_SF 登陆器.exe` 放到原「OF_SF 登陆器」文件夹的**上一级**运行（或将新版 ZIP 覆盖解压至原文件夹），即可保留已有连接设置与 `Client` 游戏副本。
3. **连接区服**：输入服主提供的域名或 IP（默认端口 `18443`），按 **F1** 可随时查看内置帮助。

## 从源码构建

环境要求：Windows x64、Python 3.11+、.NET SDK **9.0.306**、.NET Framework 4.8 Developer Pack、`openssl`（回归测试用），以及已完成 `hydrate.py` 资源导入的 `OF_SF` 仓库。

```powershell
# 打包单文件 EXE 与便携 ZIP
py -3 tools/package_player_patch.py --server-checkout ../OF_SF --artwork "素材目录/poster112_绿荫小憩.png" --output dist/OF_SF-Launcher-1.1.12-Windows-x64.zip

# 运行回归测试
py -3 tools/test_player_mod.py
py -3 tools/test_player_patch.py --server-checkout ../OF_SF --archive dist/OF_SF-Launcher-1.1.12-Windows-x64.zip
```

### 旧兼容版复现构建（可选）

不含三渠道直连模块、沿用公开 `r9` 启动方式的兼容包构建脚本保留在 `tools/`，输入均强制校验 SHA-256 且读取固定 Git 提交，不受 `main` 后续演进影响：

```powershell
# 从公开 r9 ZIP 重建 r13-compat.1
py -3 tools/build_compat_help.py --r9-zip OF_SF-Launcher-1.1.12-Windows-x64.zip --server-checkout ../OF_SF --output dist/compat.1

# 从已验收的 r13-compat.2 ZIP 生成含兑换码转发的 r13-compat.3
py -3 tools/build_compat_gateway.py --base-zip OF_SF-Launcher-1.1.12-r13-compat.2-Windows-x64.zip --server-checkout ../OF_SF --output dist/compat.3
```

## 声明

本项目仅供技术学习与交流，使用者须自行承担使用责任。相关游戏素材权利归原权利人所有，如有侵权请联系维护者删除。
