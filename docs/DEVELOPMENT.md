# 0.7.18 开发和发布

[玩家说明](../README.md) · [Mod 适配与构建](../compat/managed-relay/README.md) · [区服架构](https://github.com/YCLiuge/OF_SF/blob/rust_rebuild/docs/architecture.md)

## 构建和测试

准备 Visual Studio 2022 C++ x64 工具、Windows SDK 10.0.22621.0、.NET Framework 4.8 SDK 与 Python 3.11 或更高版本。在仓库根目录执行。

```powershell
.\build.ps1
.\build.ps1 -TestHooks
python -B tests\resource_overlay.py
python -B tests\verify.py --runs 30
```

正式版和测试版分别输出到 `artifacts\Release` 与 `artifacts\Release-test`。只分发正式版。

| 专项 | 入口与依赖 |
| --- | --- |
| TLS、登录和重连 | [verify.py](../tests/verify.py) 可传入 `--openssl`、`--gateway-kit`、`--host-kit`、`--pg-bin` 和 `--protocol-kit`。网关来自同版便携包内的 `OverField-Server`。 |
| 受管 Mod | [签名同步](../tests/mod_content_sync.py)、[缓存修复](../tests/managed_cache_repair.py)和[失败回退](../tests/managed_fallback.py)需要测试版、OpenSSL 和 Python cryptography。 |
| 本机开服 | [host_status.py](../tests/host_status.py) 使用模拟状态。`--diagnostics` 需要 psutil。[private_host.py](../tests/private_host.py) 用 `--kit` 和 `--upgrade-kit` 在测试库检查版本升级。 |

## 运行方式

原版和兼容玩家包通过本机网关连接。启动器在 `ACCOUNT` 连接登录，游戏使用独立 `GAME` 连接。原生联机分支可选择 `of-launch.json`。

「开服设置」支持自备 Rust 服务端、监听地址、端口和已有 PostgreSQL。已有数据库沿用原连接设置。游戏库和管理库可分别使用 `OFSF_DATABASE_URL`、`OFSF_OPERATOR_DATABASE_URL`。外部连接串只在当前会话使用。

## 打包与更新

- [完整便携包](../tools/package_portable.py) 需要正式 EXE、Rust 服务端 ZIP、EDB PostgreSQL 17 Windows x64 ZIP、VC143 CRT、玩家组件与 .NET 6.0.36 x64 运行库。原版资源视图和互操作缓存的参数见 `--help`。
- [更新既有便携包](../tools/repack_portable.py) 时提供基包 ZIP、已核验的 SHA-256、新 EXE 和空闲输出目录。替换主服时还需 `--game-server` 和 `--server-sha256`。工具复读 ZIP 并生成校验文件。
- 自更新只替换 EXE。先完成正式版签名，再用 [make_update.py](../tools/make_update.py) 生成清单。先发布 EXE，最后发布清单。签名更新须通过 Windows 信任验证并沿用原签名密钥，换密钥请发完整包。

```powershell
python -B tools\package_portable.py --help
python -B tools\repack_portable.py --help
python -B tools\make_update.py artifacts\Release\OFLauncher.exe --output artifacts\Release\of-launcher-win-x64-v2.json
```

默认更新通道为 `launcher-cpp-stable`。本地验证可把 `OF_LAUNCHER_UPDATE_FEED` 指向测试清单绝对路径。
