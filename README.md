# 开放空间 · Android 启动器

**玩家请看 [安装、更新和排障](INSTALL-LAUNCHER.md)。** 已装启动器可直接点「检查更新」。当前小启动器为 **0.2.6**，清单 **36**，游戏登录组件 **r34**。

本分支维护小启动器，负责安装、下载、断点续传和本地导入。游戏本体、登录组件、区服线路和签名材料由发行环境提供。PC 版在 [Cpp_Rebuild](https://github.com/YCLiuge/OF_SF_Launcher/tree/Cpp_Rebuild)。

## 安装为何中止

在小米 Android 17 上，系统单独解析登录分包会报 33，回传「安装 3」。当本机游戏匹配清单时，启动器优先将已安装的基础包和新登录组件一起交给系统。现有资源分包继续保留。其他设备默认只更新小分包，遇到解析错误时可改用本机基础包。

## 改哪里

| 任务 | 入口 |
| --- | --- |
| 改首页和安装流程 | [DeliveryActivity](bootstrap/java/org/ofsf/launcher/DeliveryActivity.java) · [DeliveryPanel](bootstrap/java/org/ofsf/launcher/DeliveryPanel.java) |
| 查版本选择和设备兼容 | [DeliveryPlan](bootstrap/java/org/ofsf/launcher/DeliveryPlan.java) · [LoginUpdate](bootstrap/java/org/ofsf/launcher/LoginUpdate.java) |
| 查安装、系统确认、错误编号 | [GameInstaller](bootstrap/java/org/ofsf/launcher/GameInstaller.java) · [InstallResult](bootstrap/java/org/ofsf/launcher/InstallResult.java) · [InstallIssue](bootstrap/java/org/ofsf/launcher/InstallIssue.java) |
| 查签名清单、下载和续传 | [GameRelease](bootstrap/java/org/ofsf/launcher/GameRelease.java) · [Distribution](bootstrap/java/org/ofsf/launcher/Distribution.java) · [Transfer](bootstrap/java/org/ofsf/launcher/Transfer.java) |
| 查本地导入和游戏交接 | [GameArchive](app/java/org/ofsf/launcher/GameArchive.java) · [VerifiedResources](bootstrap/java/org/ofsf/launcher/VerifiedResources.java) |

## 本地验证

准备 Python 3.11+、JDK 17+ 和 Android SDK Platform 35。将 `ANDROID_SDK_ROOT` 指向 SDK 根目录，也可以放在仓库的 `.sdk` 下。

```powershell
python -B tools/test_delivery.py
```

脚本编译小启动器 Java 源码，测试安装状态、设备选择、空间提醒、分块复用和短读重试。要校验实际整包，再传入含 `payload.json` 的交付工作目录和原始文件。

```powershell
python -B tools/test_delivery.py $work $apks $zip
```

真机验收先记下已安装的登录组件和所有 APK 摘要。测试取消再试、重开启动器、更新旧组件。最后核对首页显示 r34，原有基础包和资源分包摘要不变。已准备过游戏的设备还应显示「游戏已就绪」。

## 发行构建

使用 Windows、Android Build Tools 35.0.0 和 Python 包 `cryptography`。每次使用新的工作目录。准备 `payload.json`、`routes.txt`、`launcher-update/ofsflauncher-r34.apk` 和空的 `objects/`。签名使用授权的 PKCS#12 文件，密码由发行环境传入 `OFSF_SIGNING_PASSWORD`。

```powershell
python -B tools/package_bootstrap.py $work --sdk $env:ANDROID_SDK_ROOT --keystore $keystore --sequence 36 --revision 34
```

以上参数用于复核 0.2.6。发布新内容时递增清单序号和 [Manifest](bootstrap/AndroidManifest.xml) 中的版本。先核验 APK 和对象摘要，再切换签名清单。小启动器与游戏登录组件有各自的版本号。
