# PC 受管 Mod 开发

[0.7.18 玩家操作](../../docs/MOD.md) · [区服工程](https://github.com/YCLiuge/OF_SF/tree/rust_rebuild) · [公开 SDK](https://github.com/YCLiuge/OF_MOD_SDK)

这里维护 PC 宿主、作者模块适配和离线测试。以下说明对应候选源码，实际功能由区服签发版本决定。查看状态时用左 Alt+9 打开原控制台。

| 命令 | 用途 |
| --- | --- |
| `ofsf status` | 查看联机频道或当前公聊绑定状态。 |
| `ofsf emoji` | 打开或收起表情面板。 |
| `ofsf watch` | 打开或收起共看面板。 |
| `ofsf relay off` 或 `net disconnect` | 本次运行停止同服联机和自动重连。 |
| `ofsf bind` | 停止中继，切换到原有受管角色公聊。继续用 `ofsf say nearby`、`ofsf say world` 和 `ofsf retry`。 |
| `ofsf revoke` | 停止中继并请求撤销角色联动。 |
| `ofsf relay` | 重新开启同服联机。已绑定公聊时先执行 `ofsf revoke`。 |

## 按作者源码核对功能

上游为摄像姬团队的 [jianx14/OverField-Mod 60484ca](https://github.com/jianx14/OverField-Mod/tree/60484ca3c1ec18965872f148e1cd2942112c7640)。上游、游戏和第三方资源保留各自署名和使用条件。归档中未见明确的开源许可文件，使用前请按原有授权确认分发范围。

本目录包括宿主适配、构建转换和测试。共看部分的 [RelayDashSource.cs](RelayDashSource.cs) 与 [LiveHttp.cs](Live/LiveHttp.cs) 对接作者 `BilibiliScreenModule` 的媒体源和直播访问逻辑。完整作者源码、游戏互操作库、表情图片及部署路由由有权使用的开发者另行准备。开发独立玩法时可以直接使用公开 SDK。

主逻辑在启动时加载。表情、共看与宿主共享一条中继连接。其他十个模块从「玩法」按需启用。关闭窗口保留棋桌、画架等场景状态。「停用」或在相应命令后加 ` off` 可卸载。选择象棋、猜画、街机时会收起其他两项的窗口。

| 作者模块及版本 | 入口 | 受管方式和边界 |
| --- | --- | --- |
| Logic 1.0.8 | 左 Alt+9、工具 | 作者工具动作和主逻辑。保留既有业务连接、相机、船只兼容接口。受管模式不开放外部命令服务。 |
| EmojiModule 1.0.8 | 原生聊天页、快捷栏、左 Alt+8 | 复用作者原生表情列表、消息行和身份识别。图片来自签名发布代。主机按区服身份定位公开气泡，私聊只进入对应联系人的对话。 |
| BilibiliScreenModule 1.5.9 | `ofsf watch` | 复用作者屏幕、公开媒体解析、分集与本机预设。游客播放，不读取账户 Cookie，不调用外部 FFmpeg。 |
| ChineseChessModule 1.0.7 | `ofsf chess` | 选「放置棋盘 / 创建房间」执红，另一端选择棋桌加入执黑或旁观。保留近桌交互和离场退座。 |
| DrawGuessModule 1.1.4 | `ofsf draw` | 自由画架和房主主持的猜画。客人按 Alt 点已绑定画架加入。作品另存于游戏目录 `UserData/DrawGuess/Paintings`。 |
| ArcadeModule 1.0.32 | `ofsf arcade` | 原生协同玩法页、同频道房间、信标和空中消失方块。依赖区服 ARCADE。离场后的旧排行榜只可刷新列表。 |
| LocalHomeModule 1.12.0 | `ofsf home` | 主动开启后订阅同频道布局，关闭时撤回。沿用作者家具、机关和心跳。 |
| HomeEditorModule 1.0.0 | `ofsf editor` | 作者家具编辑工具。确认摆放前请检查预览。 |
| GameOptimizerModule 1.2.1 | `ofsf perf` | 主动启用优化面板，卸载恢复仍由其控制的设置。 |
| ChatGuardModule 1.2.2 | `ofsf guard` | 作者本地聊天过滤及限流。 |
| MapHotUpdateModule 1.0.6 | `ofsf map` | 作者本机地图运行时。菜单可载入、回滚、查看状态。控制台后缀 `load`、`rollback`、`status`。采用游戏目录的 `UserData/MapHotUpdate/manifest.json` 和对应本地地图。 |
| MemorialPlacementModule 1.1.1 | `ofsf memorial` | 作者纪念物摆放运行时。从同一受管发布代读取 `Resources/memorial/placement.json` 和 ID、摘要匹配的 `.bundle`。未附模型时提示并保持停用。 |
| OfContractsModule 0.1.0 | `ofsf modules` | 本机模块目录。输入 `ofcatalog modules` 复查。只向已加载模块派发允许的本机动作。 |

PC 使用作者原有 `ILogic` 与 `IServiceProvider` 生命周期。代码生成的模块清单来自 [author_modules.py](author_modules.py)。菜单和构建共用同一份模块 ID、优先级和命令表。作者旧宿主保留已有业务传输和通用工具，新增功能不需要再次加载独立的表情或共看 DLL。未提供地图和纪念物资产的候选包不具备对应的实景内容。

### 原生表情与角色气泡

[emoji_presentation.py](emoji_presentation.py) 在构建目录内适配作者 60484ca 版本的两个文件。PC 的 `stage_emoji()` 直接调用这两个函数。其他宿主可用 `python -B emoji_presentation.py chat <NativeChatIntegration.cs> <生成文件>` 和 `python -B emoji_presentation.py bubble <NativeEmojiBubble.cs> <生成文件>` 生成同样的展示调整，再应用各自的接口适配。输入和输出应为不同路径。

- 表情列表沿用游戏分配的格子和作者的点击绑定。图片按原比例铺入白色方格，去掉额外的边距与字幕。聊天行继续使用游戏的 `SetMessageExpression`。15 张正方形 JPEG 均按原图、原摘要交付。
- [RelayEmojiImages.cs](RelayEmojiImages.cs) 保存已验证的压缩数据，按需创建 Unity 纹理和精灵，防止切换场景时未绑定的图片被自动清理。如果游戏主动销毁了对象，下一次请求会重新创建。退出时显式释放。
- [RelayEmojiBubble.cs](RelayEmojiBubble.cs) 只为公开消息解析已确认的角色，将头顶骨骼和图片传给 `NativeStickerBubble.Show(target, sprite)`。气泡的尺寸、动画、跟随和显示时间由原生标题界面控制。角色不在当前场景时，聊天记录仍保留图片。私聊不调用气泡，也不发送公共预览。

### SDK 扩展

**玩家操作**　左 Alt+6 →「扩展」，翻页找到 `启用 · ofsdk_trail`。独立包首次出现时默认关闭。点「启用」后，本机会记住这个区服的选择。进入游戏频道即可点击包名下的动作，点「指令」后按左 Alt+9 查看用法，也可直接输入 `ofsdk_trail`。关闭窗口不会停用。点「停用」会立即卸载该包，下次启动也保持关闭，其他包继续运行。

**更新与移除**　启动器成功同步并重启游戏后，菜单按所选发布代更新。已启用包的 DLL 只要内容有变，包括内嵌资源变更，就会暂停加载并显示「已变更，确认启用」。核对来源后可重新确认，或点「不启用」清除记录。发现变更时旧授权即作废，即使随后降回旧版本也要确认。区服移除包时会清除该包记录，重新加入时默认关闭。仅换线或其他包更新不影响选择。

**保存位置**　选择保存在当前 Windows 用户的 `%LOCALAPPDATA%\OverField\ModChoices`，同一系统用户下的游戏角色共享。宿主按已验证的区服、发布频道和签名公钥区分记录，逐包核对模块 ID 与 DLL 的 SHA-256。启动和手动启停时才读写，菜单刷新使用内存。设置不可用时不会按损坏或无法读取的记录自动启用。停用会先写入撤销记录，以便主设置文件解锁后生效。如果目录也无法写入，面板会提示保存失败，下次启动请复核状态。

**兼容和权限**　新版受管宿主在加载独立程序集前检查授权和程序集名称。旧宿主缺少 `ManagedHost.IsSdkPackEnabled(string)` 时，新版 SDK 入口保持停用，但旧宿主可能已载入 DLL。区服应先更新宿主，再接入独立包。DLL 以游戏进程权限执行，只应分发已审核、可信的代码。

[Community](https://github.com/YCLiuge/OF_MOD_SDK/tree/main/packs/Community) 通过 `ofsf_sdk_pack` 挂载在「扩展」。命令面板输入 `ofsdk` 查看已注册动作。发出邀请不会直接打开对方的窗口，接收人需明确接受。宿主服务 `ManagedHost.TryOpenFeature(string)` 支持本机受限键 `chess / draw / watch / emoji / home / perf / arcade`。Community 支持象棋、绘画、共看和街机邀请。按钮名优先读取 `IReadOnlyDictionary<string,string>`，没有标题的旧包仍显示命令。点击时重新解析 `IReadOnlyDictionary<string,Action>`，卸载后不会持有旧委托。

在技能按钮尚未出现的场景里，仅 SDK 与主动加载的可选模块提前收到更新。作者原有主逻辑与自定义模块保留原初始化时机。不会从聊天消息中执行其他玩家的控制台命令。

共看使用同一频道的屏幕快照。每台设备分别拉取媒体。PC 在保存的屏幕前调节大小、亮度与音量，左 Alt 释放鼠标，× 隐藏面板，「退出共看」停止播放。房主换频道前先收起屏幕。

## 构建来源

在这些仓库的共同父目录下运行。使用 Windows、Python 3.10 以上、cryptography、.NET SDK 和 .NET 6.0.36 x64 共享运行库。专项测试还使用 .NET 8、.NET 9 和本机 OpenSSL。实际编译器按 `dotnet --version` 选择。已验证 SDK 9.0.306 和 .NET 6.0.36。

| 输入 | 本机来源 |
| --- | --- |
| PC 宿主及 Chat.Client 兼容底座 | `OF_SF_Rebuild/.local/managed-mod/exact-source` 中的作者提交 `1ff9d52079f7e4d09253357721612262a5aa1af9` 与 `OF_SF_Rebuild/compat/managed-mod` 受管构建器。协议与权限见同一工程的 `MODS.md`。 |
| 13 项作者功能 | `OF_Launcher_Cpp/artifacts/managed-inputs/author-60484ca` 下的 C# 与项目文件。通过 `--author-source` 可指定已校验的副本。 |
| 互操作与编译元数据 | `overfiled-mod/artifacts/ofsf-local/Client/MelonLoader/{Il2CppAssemblies,net6}` |
| 本机启动器验收 | `OF_Launcher_Cpp/artifacts/release-0.7.18/test/OFLauncher.exe` 和该版本便携包的 `stock-client` |
| 15 张作者表情 | `OF_Launcher_Cpp/artifacts/managed-inputs/emoji-4e` 中经固定摘要校验的规格、JPG 和名称映射。原 `prepare_author_emoji.py` 仅保留用于历史材料复核。 |
| 跨端检查 | 安卓 `mod_edition/NativeEmojiBar.cs` 共享栏、`EmojiSession.cs` 及测试夹具。`overfiled-mod/server.zip` 的两张旧 PNG 只用于旧代升级检查。 |

新检出可用 [prepare_author_source.py](prepare_author_source.py) 从原作者提交的 GitHub 源包和完整树清单恢复输入。工具校验固定的文件列表摘要、每个 Git blob 和目录范围。它只提取 C#、项目和说明文件。已有目录不自动覆盖。构建器核对模块摘要，直接调用 Roslyn，不执行上游 MSBuild 目标。

```powershell
$relay = "OF_Launcher_Cpp/compat/managed-relay"
$source = "OF_Launcher_Cpp/Temporary/pc-author-60484ca"
python -B "$relay/prepare_author_source.py" --archive "$source/author-source.zip" --tree "$source/tree.json"
```

## 本机复验与未签名输入

只做本机编译和 .NET 检查，可运行 `python -B "$relay/build_relay.py"`。脚本会在 `OF_Launcher_Cpp/Temporary/managed-relay-*` 创建隔离副本，使用临时测试证书、随机命名管道和本机回环端口。不安装、不签发、不连接线上区服。

同一父目录下有 `OF_Mod_SDK` 源码时，运行 `python -B "$relay/build_relay.py" --sdk-only` 单独复验加载器与 SDK。该检查使用实际 PC 入口、命令处理和模块生命周期，模拟聊天与游戏界面，覆盖原包和两个独立包的并行启停、摘要与程序集名称校验、频道切换和旧按钮失效。临时目录模拟重启、不同区服与签名公钥、同名包升级与降回、移除重装、设置锁定和损坏，并用模块初始化器检查确认前没有执行新代码。

单独复验共看收屏可在共同父目录执行 `python -B OF_Launcher_Cpp/compat/managed-relay/build_relay.py --watch-only`。普通构建也会运行这项检查。它校验作者源码摘要，编译与宿主相同的 `WorldScreen` 构建副本和 PC 播放器，用本机替身模拟 Unity、会话与媒体源，无需连接网络、启动游戏或准备发布包。

直播使用两个播放槽，当前片段显示时，下一段在后台准备。退出时先释放两面场景屏，再清理片段文件。单个解码器的 `Stop()` 抛错时，仍会尝试解绑纹理、释放备用槽并停用屏幕。播放中的切片交接若失败，仍显示错误卡并允许重试。[离线测试](tests/WatchSurfaceCheck.cs)覆盖点播、直播准备中、等待首帧、交换前后、单次与持续停止失败、重复退出和重新放屏。测试检查场景对象停用、音源静音、回调解绑、纹理和片段回收。真实场景遮挡、原生解码器和音频输出仍需在游戏中验证。

完整检查采用独立的新目录。使用 PowerShell 7 和支持 `-PackId` 的 SDK，选择已含 `Mods/mod.dll` 的测试客户端目录。以下示例保留 Community，同时加入独立示例 TrailSignal。每次复验需使用空闲的输出路径。数字和代号仅供本机测试。

```powershell
$relay = "OF_Launcher_Cpp/compat/managed-relay"
$client = Read-Host '输入测试客户端的 Client 目录'
$pack = (Resolve-Path -LiteralPath './OF_Mod_SDK/packs/Community').Path
$sdk = ./OF_Mod_SDK/tools/Build-PC.ps1 -Client $client -Pack $pack
$trail = ./OF_Mod_SDK/tools/Build-PC.ps1 -Client $client -Pack ./OF_Mod_SDK/samples/TrailSignal -PackId trail
$out = "OF_Launcher_Cpp/artifacts/pc-local-" + [Guid]::NewGuid().ToString("N")
python -B "$relay/build_relay.py" --boards --sdk-package $sdk --sdk-package $trail --output $out --sequence 8 --generation pc-local-check-8
python -B "$relay/tests/package_check.py" $out
python -B "$relay/tests/author_check.py"
python -B "$relay/tests/emoji_catalog_check.py" --package $out
python -B "$relay/tests/launcher_check.py" --source "$out/source"
```

- `--boards` 在回环环境复验双端入座、观察、退座、隔离、画架移除、猜画轮换和密词可见范围。
- 默认[路由示例](system_origins.json)只包含 `test.invalid:18443`。部署构建通过 `--system-origins <经审核的本机 JSON 文件>` 显式指定域名和端口组成的字符串数组。该输入独立于作者包。测试从候选宿主读取编译后的清单，本机回环不会访问该域名。
- `emoji_catalog_check.py` 检查两端表情摘要与缓存更新，并用游戏模型替身运行作者实际消息行、联系人、历史合并与清理方法。它还直接编译 PC 的贴图缓存，模拟只有 Alt+8 首页四张图片绑定界面时发生场景清理，检查 15 张图片依次滚入视野、再次打开、单独销毁纹理或精灵后的恢复与退出释放。
- `author_check.py` 使用作者本机服务和 PC 街机控制器复验多房间、信标、入座、场景变化和退局后的房间切换。家园部分使用作者布局编解码器和安卓订阅测试夹具，场景 UI 为替身。
- 每个 `--sdk-package` 读取一个 SDK 目录的 `spec.json` 和单个 DLL，校验路径、大小、摘要、模块身份和优先级 210。省略 `-PackId` 构建原包 `OfSdkPack.dll`。独立包的 ID 匹配 `^[a-z][a-z0-9_]{1,15}$`，如 `trail` 对应模块与命令 `ofsdk_trail`、文件 `ManagedModules/OfSdk_trail.dll`、程序集 `OfSdk_trail`。资源嵌入 DLL。重复 ID 会中止构建。标准 15 图候选含 28 个对象，两个 SDK 包各加一个。
- `--carry-from` 可传入同一 realm 和 channel 的早期完整输入目录，保留附加的模块、数据和媒体。旧宿主与标准模块按当前源码重编译。不同摘要的同名媒体或 SDK 包会阻止合并。要移除或替换独立包，请按目标清单提供所有需要保留的输入，避免从旧目录带回原包。普通模式的本地目录不会被扫描或覆盖。
- `launcher_check.py --metadata-only` 只做便携运行库、真实模块装载和游戏方法名称检查。完整模式还会使用 C++ 测试启动器验证模拟角色的两次连接、表情、屏幕及撤销。可用 `--launcher`、`--stock` 指定其他测试版本。
- x64 Visual Studio 开发者 PowerShell 下，增加 `--media-check` 让 Windows Media Foundation 对普通与分片 H.264、AAC 测试轨分别走直连 MP4 和合并 DASH，验证本机解码与缓存释放。模拟的媒体地址不需要访问平台。

输出为 `source/`、`SHA256SUMS.txt` 和 `spec.json`。真实签发由区服维护者使用 `OF_SF_Rebuild/tools/publish_mod_content.py` 核对授权、完整对象、到期时间、频道序号和唯一代号。保留旧代供回退。测试目录本身不会改变线上版本。

### 双端验收范围

离线检查覆盖签名图片表、帧协议、旧端兼容、重连、同名换角、私聊隔离、拖拽阈值、安全区布局和加载器生命周期。接口解析无法证明真实游戏界面显示正确。游戏验收应覆盖下面几项。

1. 默认分辨率和窄窗口分别确认原生按钮可用，拖动入口与标题栏、隐藏、重启、换分辨率，再用左 Alt+6、左 Alt+9 恢复访问。
2. 进入游戏并切换场景，先不打开 Alt+8，从原生聊天的「附近 → 默认表情」滚到底。确认 15 张扩展图都填满白色方格，格子下方没有英文名称。关掉列表并重新打开，检查第五张喝水和最后一张理财大师，再滚回原生表情确认图标和点击动作已恢复。
3. 两个角色分别从 PC 与安卓的原生栏发送附近、世界和私聊表情。对照原版图片行的大小、气泡背景、跟随和自动消失时间。角色走出镜头后，聊天记录仍应有图。双方相应聊天页各有一条消息，第三人看不到私聊，私聊不会触发头顶气泡。
4. 邀请方与接收方分别测试接受、超时和临时离场。切换街机房间、家园订阅和共看分集后确认退出时释放输入。实景地图和纪念物需准备相应本地包或签名资源。

## 连接与资源边界

- 宿主验证启动器选择的签名发布代和对象后，使用启动器提供的同源 WSS、模块标识与 TLS 叶证书指纹。指纹错误时直接失败。内部连接标识 `current-realm.invalid` 仅供现有连接去重，不做 DNS 解析。
- 0.7.18 在没有显式指纹或私有 CA 的系统信任线路上可能不提供叶指纹。仅在 `ofsf/stable`、`OF_SF_REALM_URL` 的 HTTPS 主机和显式端口、WSS 的同一主机与端口、固定路径 `/mod/v1/session` 以及[审核过的域名列表](system_origins.json) 全部匹配时，才启用系统默认的完整证书链和主机名验证。该列表编译进签名宿主，不能由运行时外部配置扩展。新增线路需审核、重新构建并签发。
- 本机管道核对启动器 PID 和进程创建时间。游戏续签凭据保留在启动器。一次性角色票据仅进入第一个二进制请求，发送后清零。中继连接禁用 HTTP 重定向。
- 成功收到对应物理频道的 `RelayReady`、核对角色和频道、同步成员列表后才允许面板发送。每个二进制消息最多 16384 字节，长消息保留换行并拆分传输。
- 只使用已签发 `Resources/emoji/` 或 `Resources/emojis/` 下的 PNG、JPG、JPEG。显示前重验 SHA-256、长度及图片格式。上限 128 张，每张 128 KiB、宽高各 1 至 512 像素。收到未收录的摘要会直接忽略，不从聊天内容下载文件。
- 共看复用表情所在的 WSS 连接。`SCREEN` 和 `SCREENMSG` 只同步频道、屏幕位置、房主、BV 号、分 P 和播放状态。客户端按会话 ID 判断房主，加入时和每隔 5 秒补取快照，按版本和服务器时间排除过期更新。退出会取消本机加载并释放屏幕与临时缓存。
- 视频由本机通过 HTTPS 访问 B 站 API 和限定的 CDN，带 B 站 Referer，不读取登录 Cookie，不启动外部 FFmpeg。解析后的媒体只经随机路径的 `127.0.0.1` 代理交付本机播放器，不向区服或其他玩家发送媒体地址和字节。
- 公开表情沿用 `EMOJI / EMOJIMSG` 和 v2 范围标记，接收区服可选的数字 `fromUid`。私聊使用 `EMOJIPRIVATE / EMOJIPRIVATEMSG`，发送者本地回显保留点击时的联系人 ID。仅公开表情在共同识别的旧端拒绝新命令后允许用旧文本标记。
- 家园沿用 `LHP1:on`、`LH2:`、`LHM1:`、`LHMH1:` 和 `LHP1:off`。街机走 `ARCADE` 与 `ARCADE_EVENT`，不另开业务连接。
