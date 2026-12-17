"""Build and test a PC managed relay generation. Never installs or signs a release."""
import argparse
import hashlib
import importlib.util
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile

HERE = Path(__file__).resolve().parent
LAUNCHER = HERE.parents[1]
WORKSPACE = LAUNCHER.parent
REBUILD = WORKSPACE / "OF_SF_Rebuild"
MANAGED = REBUILD / "compat/managed-mod"
MELOADER = WORKSPACE / "overfiled-mod/artifacts/ofsf-local/Client/MelonLoader"
MOBILE = WORKSPACE / "OF_SF_Launcher/android/game_mod/mod_edition"
AUTHOR = LAUNCHER / "artifacts/managed-inputs/author-60484ca"
AUTHOR_REVISION = "60484ca3c1ec18965872f148e1cd2942112c7640"
SCREEN = AUTHOR / "BilibiliScreenModule"
EMOJI = LAUNCHER / "artifacts/managed-inputs/emoji-4e"
EMOJI_SPEC = "3fee4917a0b4cbf0513fef33e2d76c9648e86619088f39219fbdf38a24a85ad8"
SDK_PATH = "ManagedModules/OfSdkPack.dll"
SDK_ID = "ofsf_sdk_pack"
EXAMPLE_ORIGINS = HERE / "system_origins.json"
sys.dont_write_bytecode = True
spec = importlib.util.spec_from_file_location("author_modules", HERE / "author_modules.py")
authors = importlib.util.module_from_spec(spec)
spec.loader.exec_module(authors)
spec = importlib.util.spec_from_file_location("emoji_presentation", HERE / "emoji_presentation.py")
presentation = importlib.util.module_from_spec(spec)
spec.loader.exec_module(presentation)
spec = importlib.util.spec_from_file_location("managed_builder", MANAGED / "build.py")
base = importlib.util.module_from_spec(spec)
spec.loader.exec_module(base)
replace = base.replace

# Preserve the two reviewed media objects and paths from taptap-20261210-1.
# No binaries from the older, unmanaged author package are accepted.
MEDIA = {
    "Resources/emoji/test_angry.png": (28575, "7e4a3b47a39af3d15f2927d97c2982932e39f9e78b79dbfd3306145432d91aa7"),
    "Resources/emoji/test_smile.png": (25860, "1cabd62b51f0a9b3c2929b1e5fba6ae87a9c4ed7f6e6b9304e197b414528fbe1"),
}

# Source at 60484ca. Optional playlist storage uses the author's existing
# UserData/BilibiliScreen format, kept separate from the signed release.
SCREEN_DIGEST = {
    "MediaPlaylist.cs": "cc7810a6466ed3bf1c1fc2b057645092813b78b1cc491a6f969aae0215275203",
    "PlaylistPlayback.cs": "6096152af75c663e57f6aea98ad103982e9087bc5bb584af0c2c73e8aef23cad",
    "TimelineInteraction.cs": "c2294e5713c442983a823f179f0ac5b4f17da858b17a584e3856a4d116b367a6",
    "BilibiliSource.cs": "7fa891f785e1d73da3cfafb418a25bf3da481210397efaa57bb7c9f3aa2738b5",
    "BilibiliPaths.cs": "217d45252785855148c42e52fea8af3da80ae10ca0e35a71998c207650de0a79",
    "EpisodePagination.cs": "5afdac00a923b6cdffbfa95028ce56abe249af12b1689810f948a3a08d4bbc31",
    "PlaylistLibrary.cs": "e204057306a842a22454cd0fed6936fd98003c34b9fafcbafa207d5b02d62e62",
    "DashMedia.cs": "c03d90a34d28b31abe38fe4ca24d1ebb2ed6829a3148aebddfb839ee3f44c4ee",
    "WorldScreen.cs": "faa3c7a74962eb370d69e688fc7e931e9fcfb9f71c425371e6b597d93099a7b6",
    "PlaybackSync.cs": "e2b760671a7b3a9a70340b72be91fd3d08b8b72cc7c8825dbc337ba901e340ae",
    "VideoPresentation.cs": "0edae9acfaba1dc582bce7073304508302d1f2c2c48972bb95634949bf1bd3d6",
}


def managed_source(text):
    # Keep the author's anonymous MP4 resolver and restricted HTTP Range proxy.
    # A signed host must never pick up an arbitrary ffmpeg.exe or saved cookies
    # from the player's install. Omit those code paths from the compiled image.
    def omit(first, end):
        nonlocal text
        start = text.index(first)
        text = replace(text, text[start:text.index(end, start)], "")

    omit("    /// <summary>Client-only", "    public sealed partial class")
    text = replace(text, "public sealed partial class", "internal sealed partial class")
    omit(", Func<string, string, string, CancellationToken, Task>? remux", ")\n")
    omit("            remuxOverride = remux;", "            client =")
    omit("        private string session", "        private string? localMedia")
    omit("        private readonly Func<string, string, string", "        public string PlaybackMode")
    omit("        public bool IsFfmpegAvailable", "        public int ActualQuality")
    text = replace(text, "await StopProgressiveAsync().ConfigureAwait(false);\n                var view =", "var view =")
    omit('                Status = "正在解析 DASH"', "                JObject? play")
    # A P2+ selection cannot match the P1-only season, use its page list.
    text = replace(text, "ReadPlaylist(view, bvid)", "ReadPlaylist(view, bvid, page)")
    omit("                InvalidOperationException? lastUnsupported", "                foreach (int candidateQuality")
    text = replace(text, "catch (InvalidOperationException ex) { lastUnsupported = ex; }",
                   "catch (InvalidOperationException) { continue; }")
    # Prefer a seekable single-file MP4. Only cache DASH tracks when none is available.
    fallback = "return await ResolveDashAsync(bvid, cid, quality, linked.Token).ConfigureAwait(false);"
    for condition in ("play == null || parts == null", "trusted.Count == 0"):
        begin = text.index("if (" + condition + ") throw new InvalidOperationException")
        text = replace(text, text[begin:text.index("\n", begin)], "if (" + condition + ") " + fallback)
    omit('                Status = "就绪：直连 MP4', "                return localUrl;")
    omit("            string credential =", "            using var deadline")
    omit("                if (await ServeProgressiveAsync", "                if (request.RawUrl")
    omit("            string dataDirectory = BilibiliPaths", "            string directory = Path.Combine")
    text = replace(text, 'Path.Combine(dataDirectory, "cache", Guid.NewGuid().ToString("N"))',
                   'Path.Combine(Path.GetTempPath(), "ofsf-watch-" + Guid.NewGuid().ToString("N"))')
    text = replace(text, '"video.m4s"', '"video.mp4"')
    text = replace(text, '"audio.m4s"', '"audio.mp4"')
    text = replace(text, "(remuxOverride ?? BilibiliMediaTools.RemuxAsync)", "Ofsf.ManagedMod.RelayDash.Remux")
    if text.count("2GiB下载额度") != 3:
        raise ValueError("DASH download limit messages changed")
    text = text.replace("2GiB下载额度", "512 MiB 下载额度")
    # Keep the original public CDN URL intact. Never forward query strings
    # from a rejected redirect to a manually substituted mirror.
    omit("        internal async Task<HttpResponseMessage> SendMediaAsync(",
         "        private async Task<HttpResponseMessage> SendMediaCoreAsync(")
    text = replace(text, "private async Task<HttpResponseMessage> SendMediaCoreAsync(",
                   "internal async Task<HttpResponseMessage> SendMediaAsync(")
    omit("            Volatile.Write(ref session", "            listener.Stop();")
    omit("                await StopProgressiveAsync", "                await acceptTask")
    return text


def dash_source(text):
    # Retain the author's validated track selection without the process runner.
    text = replace(text, text[text.index("    /// <summary>Local client tool"):text.index("    internal sealed class DashMedia")], "")
    text = replace(text, "2L * 1024 * 1024 * 1024", "512L * 1024 * 1024")
    return replace(text, "if (Directory.Exists(path)) Directory.Delete(path, true);", """
                foreach (string file in new[] { "video.mp4", "audio.mp4", "movie.mp4" })
                    File.Delete(Path.Combine(path, file));
                Directory.Delete(path);
            """)


def stage_screen(origin, target):
    target.mkdir()
    for name, digest in SCREEN_DIGEST.items():
        source = (origin / name).read_text(encoding="utf-8-sig")
        if hashlib.sha256(source.encode()).hexdigest() != digest:
            raise ValueError("Pinned screen file changed: " + name)
        if name == "BilibiliSource.cs":
            source = managed_source(source)
        if name == "MediaPlaylist.cs":
            source = replace(source, "public sealed partial class", "internal sealed partial class")
            source = replace(source, "ReadPlaylist(JObject view, string bvid)",
                             "ReadPlaylist(JObject view, string bvid, int selectedPage = 1)")
            source = replace(source, "entries.Any(e => e.Bvid == bvid)",
                             "entries.Any(e => e.Bvid == bvid && e.Page == selectedPage)")
        if name == "DashMedia.cs":
            source = dash_source(source)
        if name == "WorldScreen.cs":
            source = replace(source, "internal sealed class WorldScreen", "internal sealed partial class WorldScreen")
            source = replace(source, "_material.mainTexture = replacement;",
                             "if (!standby) _material.mainTexture = replacement;")
            source = replace(source, "var size = Prepared", "var size = !standby && Prepared")
            source = replace(source, "if (_material != null) _material.mainTexture = _texture;",
                             "if (_material != null && !standby) _material.mainTexture = _texture;")
            source = replace(source, "_audio.playOnAwake = false;", "_audio.playOnAwake = false; _audio.priority = 64;")
            # Only retirement is best-effort. A failed Stop during playback must still fail the handoff.
            source = replace(source, "_player.Stop(); _player.targetTexture = null;",
                             "ReleaseDecoder(_player, _audio);")
            source = replace(source, "_nextPlayer.Stop(); _nextPlayer.targetTexture = null;",
                             "ReleaseDecoder(_nextPlayer, _nextAudio);")
            source = replace(source, "if (_material != null) Object.Destroy(_material);",
                             "ReleasePoster();\n        if (_material != null) Object.Destroy(_material);")
            # The screen shares Android's placement. It is never a solid game object.
            source = replace(source, '_root.name = "Bilibili_ChannelScreen";',
                             '_root.name = "Bilibili_ChannelScreen";\n'
                             '                var collider = _root.GetComponent<Collider>();\n'
                             '                if (collider != null) collider.enabled = false;')
        (target / name).write_text(source, encoding="utf-8", newline="\n")


# UTF-8 LF source hashes. The base builder checks the remaining touched files.
DIGEST = {
    "mod/ModLoader/LogicLoader.cs": "5c2ff2490b2426b1e45589680c08256b5c0d7b31afee6f0dc7d7882764bc8538",
    "mod/ManagedHost.cs": "7e6b8862cd34ae09adc91420cc618527befb5cc74ac3875cb467f58b43b3d592",
    "mod/ManagedRelease.cs": "b9bc9256b798fd37cd86236a5d187caff59a1502e49392c9c2a5d26705353a2a",
    "mod/PlayerSession.cs": "6dc7b8f318cf5d514eaa317342940d9c602f1546a295a26b3e5f1c99d653798c",
    "服务器/Chat.Client/ChatClient.cs": "92e2de8c928078e1b4d763117f2861985150f89c741bc850e021cfa3d4d81fdf",
    "服务器/Chat.Client/ScreenClient.cs": "31a0cd9055dbb05a3a2f4699b10c2ed6a5fce2ed17e2caba8b7446510ad096dc",
    "mod/Network/CompatibilityChatClient.cs": "d26a117ad3c1a129b12385cb4ad227a77cd08aa1a485e097e72305d6b11f70d7",
    "mod/st/NetCommands.cs": "a5bb988611a6ffabd8ead7acfb5565d8a794dfc71a9c9a57b1055107e0f00aa7",
    "mod/TipMsgCore.cs": "73d67b83d37f97335e160f63c44b5b036eabdf1af83cd302d88322bef76d3d42",
    "Logic/Network/BusinessNetworkRuntime.cs": "a03c0af3ebb005e7f3074f8327f991d6ad38e5af3e8af2f9e93e8fb6a41316fc",
}


def host(text):
    text = replace(text, "public static class ManagedHost", "public static partial class ManagedHost")
    text = replace(text, 'var verified = ManagedRelease.Read(Setting(ActiveRoot), Setting("OFSF_MANAGED_REALM"),\n'
                   '                    Setting("OFSF_MANAGED_CHANNEL"), Setting("OFSF_MANAGED_MANIFEST_SHA256"),\n'
                   '                    Setting("OFSF_MANAGED_PUBLIC_KEY"),',
                   'string realm = Setting("OFSF_MANAGED_REALM"), channel = Setting("OFSF_MANAGED_CHANNEL"),\n'
                   '                    key = Setting("OFSF_MANAGED_PUBLIC_KEY");\n'
                   '                var verified = ManagedRelease.Read(Setting(ActiveRoot), realm, channel,\n'
                   '                    Setting("OFSF_MANAGED_MANIFEST_SHA256"), key,')
    text = replace(text, "foreach (var module in verified.Modules)",
                   'ReadSdkChoices(verified, realm, channel, key);\n'
                   '                foreach (var module in verified.Modules.Where(AutoLoad))')
    text = replace(text, "release = verified;", "release = verified;\n                RestoreSdkPacks();")
    text = replace(text, "loaded {verified.Modules.Length} module(s).", "verified {verified.Modules.Length} module(s).")
    text = replace(text, 'Message("已启动受管 Mod 发布代 " + verified.Id + "。");',
                   'Message("已启动受管 Mod 发布代 " + verified.Id + "。左 Alt+6 打开功能面板。");')
    text = replace(text, 'Environment.GetEnvironmentVariable("OFSF_MANAGED_WSS_CERT_SHA256"));',
                   'Environment.GetEnvironmentVariable("OFSF_MANAGED_WSS_CERT_SHA256"));\n'
                   '                ConfigureRelay(url, module);')
    text = replace(text, "while (Output.TryDequeue", "FollowRelay();\n            TickModulePanel();\n            while (Output.TryDequeue")
    text = replace(text, "Interlocked.Exchange(ref player, null)?.Dispose();",
        "CloseModulePanel();\n            StopRelay();\n            RemoveEmojiHooks();\n            relay = null;\n            Interlocked.Exchange(ref player, null)?.Dispose();")
    text = replace(text, 'if (action == "status")',
                   'if (ModuleCommand(action, parts) || RelayCommand(action, parts)) return true;\n            if (action == "status")')
    return replace(text, "ofsf status · ofsf bind", "ofsf status · ofsf relay [off] · ofsf emoji · ofsf watch · ofsf bind")


def release(text):
    text = replace(text, "internal string Id { get; }",
        "internal string Id { get; }\n        internal ReleaseItem[] Emoji { get; }\n"
        "        internal Dictionary<string, ReleaseItem> Memorial { get; } = new(StringComparer.Ordinal);")
    text = replace(text, "private ManagedRelease(string id, ReleaseItem[] modules)",
        "private ManagedRelease(string id, ReleaseItem[] modules, ReleaseItem[] emoji)")
    text = replace(text, "Modules = modules;", "Modules = modules;\n            Emoji = emoji;")
    text = replace(text, "var items = new List<ReleaseItem>();",
        "var items = new List<ReleaseItem>();\n            var emoji = new List<ReleaseItem>();\n"
        "            var memorial = new Dictionary<string, ReleaseItem>(StringComparer.Ordinal);")
    text = replace(text, "items.Add(new(path, kind, hash, size, module, priority));",
        """var item = new ReleaseItem(path, kind, hash, size, module, priority);
                items.Add(item);
                if (relative.StartsWith("Resources/memorial/", StringComparison.Ordinal) && kind is "media" or "data")
                    memorial.Add(relative, item);
                if (RelayEmoji.IsImage(relative, item) && !emoji.Any(e => e.Sha256 == hash))
                    emoji.Add(item);""")
    text = replace(text, "return new(id, items.Where(", "var result = new ManagedRelease(id, items.Where(")
    return replace(text, ".ThenBy(item => item.Module, StringComparer.Ordinal).ToArray());",
        ".ThenBy(item => item.Module, StringComparer.Ordinal).ToArray(), emoji.Take(128).ToArray());\n"
        "            foreach (var pair in memorial) result.Memorial.Add(pair.Key, pair.Value);\n"
        "            return result;")


def tips(text):
    # A local emoji row belongs to UIChatSystem. It must never trigger the
    # console parser, and the managed console does not own native history.
    text = replace(text, "var latest = messages[count - 1];",
        'var latest = messages[count - 1];\n                if (latest.Message?.StartsWith("\\u2063mod-emoji:", System.StringComparison.Ordinal) == true) return;')
    text = replace(text, "if (count >= 499)", "if (count >= 499 && !Ofsf.ManagedMod.ManagedHost.Requested)")
    text = replace(text, "command(latest.PlayerNickName, latest.Message, latest.ChatMessageType);",
        """if (!Ofsf.ManagedMod.ManagedHost.Requested ||
                    latest.PlayerID > 0 && latest.PlayerID == Il2CppInutan.PlayerSystem.Instance?.MainPlayerID)
                    command(latest.PlayerNickName, latest.Message, latest.ChatMessageType);""")
    text = replace(text, 'MelonLogger.Msg($"[收到] <{msg.From}> {msg.Text}");', '''
            if (Ofsf.ManagedMod.ManagedHost.Requested &&
                (msg.Text.StartsWith("LH2:", System.StringComparison.Ordinal) ||
                 msg.Text.StartsWith("LH1:", System.StringComparison.Ordinal) ||
                 msg.Text.StartsWith("LHP1:", System.StringComparison.Ordinal) ||
                 msg.Text.StartsWith("LHMH1:", System.StringComparison.Ordinal) ||
                 msg.Text.StartsWith("LHM1:", System.StringComparison.Ordinal))) return;
            MelonLogger.Msg($"[收到] <{msg.From}> {msg.Text}");''')
    text = replace(text, "if (!_chat.IsConnected && !_chat.IsConnecting)",
        "if (!Ofsf.ManagedMod.ManagedHost.Requested && !_chat.IsConnected && !_chat.IsConnecting)")
    return replace(text, "_chat.Tick();",
        "if (!Ofsf.ManagedMod.ManagedHost.Requested) _chat.Tick();")


def chat(text):
    # The public Chat.Client assembly keeps its original implementation.
    # Only Logic's existing LOGIC_NETWORK_TRANSPORT copy also accepts a Stream.
    text = replace(text, "#nullable enable\nnamespace Logic.Network.Transport",
                   "#nullable enable\nusing NetworkStream = System.IO.Stream;\nnamespace Logic.Network.Transport")
    return replace(text, "_stream = tcp.GetStream();", """#if LOGIC_NETWORK_TRANSPORT
            await ConnectRelayAsync(tcp.GetStream(), nick, cancellationToken, nicknameRetryCount).ConfigureAwait(false);
        }

        internal async Task ConnectRelayAsync(Stream stream, string nick, CancellationToken cancellationToken, int nicknameRetryCount)
        {
            if (Volatile.Read(ref _disposed) != 0) throw new ObjectDisposedException(nameof(ChatClient));
            _stream = stream;
#else
            _stream = tcp.GetStream();
#endif""")


def runtime(text):
    text = replace(text, "public bool IsConnected => _client?.IsConnected == true;",
        "public bool IsConnected => _client?.IsConnected == true && (!Ofsf.ManagedMod.ManagedHost.Requested || !IsConnecting);")
    text = replace(text, "if (client?.IsConnected != true || _channelBusy",
        "if (client == null || !IsConnected || _channelBusy")
    text = replace(text, 'string desired = IHomeSystem.sys == null ? "" : IHomeSystem.sys._channelId_k__BackingField.ToString();',
        """string desired;
            try { desired = IHomeSystem.sys == null ? "" : IHomeSystem.sys._channelId_k__BackingField.ToString(); }
            catch (Exception) when (Ofsf.ManagedMod.ManagedHost.Requested) { desired = ""; }""")
    text = replace(text,
        "await connection.ConnectAsync(host, port, nick, token, nicknameRetryCount: 10).ConfigureAwait(false);",
        """if (Ofsf.ManagedMod.ManagedHost.Requested)
                {
                    string channel = DesiredChannel;
                    using var handshake = CancellationTokenSource.CreateLinkedTokenSource(token);
                    handshake.CancelAfter(TimeSpan.FromSeconds(20));
                    var stream = await Ofsf.ManagedMod.ManagedHost.OpenRelayAsync(channel, nick, handshake.Token).ConfigureAwait(false);
                    try
                    {
                        await connection.ConnectRelayAsync(stream, nick, handshake.Token, 10).ConfigureAwait(false);
                        if (!Current(generation, connection) || channel != DesiredChannel ||
                            connection.Nick != nick || connection.SessionId.Length == 0 ||
                            connection.Channels.Count != 1 || connection.Channels[0] != channel)
                            throw new InvalidOperationException("区服中继角色或频道已切换。");
                    }
                    catch { stream.Dispose(); throw; }
                }
                else await connection.ConnectAsync(host, port, nick, token, nicknameRetryCount: 10).ConfigureAwait(false);""")
    text = replace(text, '_desiredChannel = desired; _joinedChannel = "";',
        """if (Ofsf.ManagedMod.ManagedHost.Requested)
                {
                    lock (_state) { if (_client != null || IsConnecting) InvalidateConnection(); }
                }
                _desiredChannel = desired; _joinedChannel = "";""")
    return replace(text, "foreach (string channel in client.Channels.ToArray())",
        """if (Ofsf.ManagedMod.ManagedHost.Requested &&
                    (client.Channels.Count != 1 || client.Channels[0] != desired))
                    throw new InvalidOperationException("区服联机频道已失效。");
                foreach (string channel in client.Channels.ToArray())""")


def loader(text):
    text = replace(text, "asm = alc.LoadFromStream(ms);",
        """if (Ofsf.ManagedMod.ManagedHost.Requested &&
                            !Ofsf.ManagedMod.ManagedHost.AllowAssembly(moduleId, dllBytes)) return false;
                        asm = alc.LoadFromStream(ms);""")
    # Original Logic needs the skill UI. SDK and explicitly opened modules
    # have independent lifecycles and may be needed in maps without that UI.
    text = replace(text, "public void Tick()", """public void Tick() => Tick(false);

        internal void Tick(bool beforeSkillUi)""")
    return replace(text, "string id = module.Id;", """string id = module.Id;
                if (beforeSkillUi && id != Ofsf.ManagedMod.ManagedHost.SdkPack &&
                    !Ofsf.ManagedMod.ManagedHost.Optional(id)) continue;""")


PATCHES = {
    "mod/ModLoader/LogicLoader.cs": loader,
    "mod/Program.cs": lambda s: replace(base.patch_program(s), "Ofsf.ManagedMod.ManagedHost.Tick(MsgUI.i.Log);",
        """Ofsf.ManagedMod.ManagedHost.Tick(MsgUI.i.Log);
            if (!init) LogicLoader.Instance.Tick(true);"""),
    "mod/MsgUI.cs": lambda s: replace(base.patch_console(s), "private bool _consoleVisible;",
        "private bool _consoleVisible;\n    internal bool ManagedConsoleVisible => _consoleVisible;"),
    "mod/ManagedHost.cs": host,
    "mod/ManagedRelease.cs": release,
    "mod/PlayerSession.cs": lambda s: replace(s, "internal async Task BindAsync()",
        "internal bool RoleOccupied => operation.CurrentCount == 0 || connection?.Ready == true;\n\n        internal async Task BindAsync()"),
    "服务器/Chat.Client/ChatClient.cs": chat,
    "mod/TipMsgCore.cs": tips,
    "mod/st/NetCommands.cs": lambda s: replace(s, "if (args.Length == 0)",
        """if (Ofsf.ManagedMod.ManagedHost.Requested)
                {
                    if (args.Length == 1 && args[0].Equals("disconnect", StringComparison.OrdinalIgnoreCase))
                        Ofsf.ManagedMod.ManagedHost.TryCommand("ofsf relay off");
                    else Log(Status + " · ofsf relay · ofsf relay off");
                    return;
                }
                if (args.Length == 0)"""),
    "Logic/Network/BusinessNetworkRuntime.cs": runtime,
}


def public_authorities(source=EXAMPLE_ORIGINS):
    values = json.loads(source.read_text(encoding="ascii"))
    if not isinstance(values, list) or not values or not all(isinstance(value, str) for value in values):
        raise ValueError("Expected an explicit list of reviewed DNS names and ports.")
    for value in values:
        host, _, port = value.partition(":")
        if (len(host) > 253 or "." not in host or not host.split(".")[-1].isalpha() or
                any(not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label)
                    for label in host.split(".")) or not re.fullmatch(r"[1-9][0-9]{0,4}", port) or int(port) > 65535):
            raise ValueError("Expected a canonical DNS name and explicit port.")
    return ", ".join(json.dumps(authority) for authority in values)


def stage_emoji(author, target):
    files = authors.reviewed(author / "EmojiModule", "1b7a9b3926a831c93757e10ba2120a270b497bfe2547f31bffa0d0865be61cf9")
    target.mkdir()
    for name in ("NativeChatIntegration.cs", "NativeEmojiBubble.cs", "NativeEmojiIdentity.cs", "EmojiTransport.cs", "EmojiStore.cs"):
        text = files[name]
        if name == "NativeEmojiBubble.cs":
            text = presentation.bubble(text)
        elif name == "NativeChatIntegration.cs":
            text = presentation.chat(text)
            # Keep bubble setup independent of chat rows and resolve by authenticated UID.
            text = replace(text, "private readonly NativeEmojiBubble _bubbles = new();", "")
            text = replace(text, "_harmony.UnpatchSelf(); _bubbles.Dispose();", "_harmony.UnpatchSelf();")
            text = replace(text, "_bubbles.Dispose();", "")
            text = authors.section(text, "        if (message.Scope != EmojiScope.Private && _sprite(",
                                   "        if (!TryAppend(message))")
            text = replace(text, "Guard(() => PublishPreview(data, message.Name));",
                           "if (privateData == null) Guard(() => PublishPreview(data, message.Name));")
            text = replace(text, "var identity = NativeEmojiIdentity.Resolve(message.From, model);", """
        var identity = NativeEmojiIdentity.Resolve(message.From, model);
        if (message.SenderId > 0)
        {
            // Recheck here as well as on receipt. A queued row may outlive a
            // profile refresh, or a different player may now own that name.
            if (identity.PlayerId > 0 && identity.PlayerId != message.SenderId) return true;
            if (identity.PlayerId <= 0) identity = identity with { PlayerId = message.SenderId };
        }""")
        elif name == "EmojiTransport.cs":
            text = text[:text.index("// Per-connection capability")]
            text = replace(text, "long PeerId = 0);", "long PeerId = 0, long SenderId = 0);")
        elif name == "EmojiStore.cs":
            # Item is the stock list ABI. Assets come from ManagedRelease.
            text = text[text.index("namespace EmojiModule;"):text.index("    private readonly string _root;")] + "}\n"
        (target / name).write_text("#nullable enable\n" + text, encoding="utf-8", newline="\n")


def stage(origin, src, author=AUTHOR, origins=EXAMPLE_ORIGINS):
    for relative, digest in base.PATCH_BLOBS.items():
        if base.blob((origin / relative).read_bytes()) != digest:
            raise ValueError("Pinned author file changed: " + relative)
    for part in ("mod", "Logic", "build", "服务器/Chat.Client", "服务器/Chat.Protocol"):
        shutil.copytree(origin / part, src / part, ignore=shutil.ignore_patterns("bin", "obj", "GameMods"))
    for name in ("ManagedHost", "ManagedRelease", "PlayerProtocol", "PlayerSession", "LauncherRoleControl"):
        shutil.copyfile(MANAGED / (name + ".cs"), src / "mod" / (name + ".cs"))
    for name in ("ManagedHost.Relay", "RelaySocket", "RelayLink", "RelayEmoji", "RelayEmojiPanel", "RelayEmojiImages",
                 "RelayWatch","RelayLivePlayer", "RelayWatchVideo", "RelayWatchPanel", "RelayWatchPlaylist", "RelayWatchSurface", "RelayDash", "RelayDashSource",
                 "RelayModules", "SdkChoices", "RelayModulePanel", "RelayLayout", "RelayPanel", "RelayEmojiNative", "RelayEmojiBubble"):
        shutil.copyfile(HERE / (name + ".cs"), src / "mod" / (name + ".cs"))
    shutil.copyfile(MOBILE / "NativeEmojiBar.cs", src / "mod/NativeEmojiBar.cs")
    stage_emoji(author, src / "mod/NativeEmoji")
    for folder in ("Live", "Playback"):
        for item in sorted((HERE / folder).glob("*.cs")):
            shutil.copyfile(item, src / "mod" / item.name)
    link = src / "mod/RelayLink.cs"
    link.write_text(replace(link.read_text(encoding="utf-8"), "/* system_origins.json */", public_authorities(origins)),
                    encoding="utf-8", newline="\n")
    for relative, digest in DIGEST.items():
        source = (src / relative).read_text(encoding="utf-8-sig")
        if hashlib.sha256(source.encode()).hexdigest() != digest:
            raise ValueError("Pinned relay file changed: " + relative)
    registry = src / "mod/RelayModules.cs"
    rows = ",\n".join(f'        ("{command}", "{title}", "{module}")'
                      for _, module, _, _, command, title in authors.REGISTRY)
    registry.write_text(replace(registry.read_text(encoding="utf-8"), "        /* author_modules.REGISTRY */", rows),
                        encoding="utf-8", newline="\n")
    logic = authors.reviewed(author / "Logic", "8eb2a56042708124102687bb75e8aa6e861c26b968b00f1860ddfeaacab33d8a")
    for name, source in logic.items():
        if name.endswith(".cs") and not name.startswith("Network/"):
            (src / "Logic" / name).write_text(source, encoding="utf-8", newline="\n")
    for relative, patch in (base.PATCHES | PATCHES).items():
        file = src / relative
        source = file.read_text(encoding="utf-8-sig")
        file.write_text(patch(source), encoding="utf-8", newline="\n")


def include_media(archive, out):
    with zipfile.ZipFile(archive) as source:
        for name, (size, digest) in MEDIA.items():
            member = source.getinfo("server/hotserver/GameMods/Mods/" + name)
            if member.file_size != size:
                raise ValueError("Unexpected media length: " + name)
            data = source.read(member)
            if hashlib.sha256(data).hexdigest() != digest:
                raise ValueError("Unexpected media digest: " + name)
            file = out / name
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_bytes(data)


def load_publisher():
    # Reuse the publisher's read-only validators. No signing material is needed.
    spec = importlib.util.spec_from_file_location("publisher", REBUILD / "tools/publish_mod_content.py")
    publisher = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(publisher)
    return publisher


def reviewed_emoji(root, out, publisher):
    root = publisher.absolute(root)
    raw = publisher.read_small(root / "spec.json", 256 * 1024)
    publisher.require(hashlib.sha256(raw).hexdigest() == EMOJI_SPEC, "Expected the reviewed 4e emoji specification")
    images = {}
    for row in publisher.read_json(raw)["files"]:
        if row["type"] != "media":
            continue
        path = row["path"]
        publisher.require(row["source"] == path and re.fullmatch("Resources/emoji/[A-Za-z]+[.]jpg", path),
                          "Unexpected reviewed emoji path")
        data = publisher.read_small(root / "source" / path, 128 * 1024)
        digest = hashlib.sha256(data).hexdigest()
        publisher.require(digest == row["sha256"] and data.startswith(b"\xff\xd8") and data.endswith(b"\xff\xd9"),
                          "Changed reviewed emoji: " + path)
        publisher.directory((out / path).parent)
        publisher.write_exclusive(out / path, data)
        images[path] = (len(data), digest)
    publisher.require(len(images) == 15, "Expected all 15 reviewed author stickers")
    return images


def sdk_path(module_id):
    if module_id == SDK_ID:
        return SDK_PATH
    if isinstance(module_id, str) and re.fullmatch(r"ofsdk_[a-z][a-z0-9_]{1,15}", module_id):
        return "ManagedModules/OfSdk_" + module_id.removeprefix("ofsdk_") + ".dll"
    raise ValueError("Unknown SDK module ID")


def sdk_input(package, out, publisher):
    root = publisher.absolute(package)
    doc = publisher.read_json(publisher.read_small(root / "spec.json", 256 * 1024))
    require = publisher.require
    require(isinstance(doc, dict) and doc.keys() == {"schema", "files"} and publisher.integer(doc["schema"], 1, 1)
            and isinstance(doc["files"], list) and len(doc["files"]) == 1, "Expected one SDK module")
    item = doc["files"][0]
    require(isinstance(item, dict) and item.keys() == {"type", "path", "source", "priority", "module_id", "size", "sha256"}
            and item["type"] == "module" and item["path"] == item["source"] == sdk_path(item["module_id"])
            and publisher.integer(item["priority"], 210, 210) and publisher.integer(item["size"], 1, 64 * 1024 * 1024),
            "Unexpected SDK pack identity or size")
    path = item["path"]
    require(not (out / path).exists(), "Duplicate SDK pack: " + path)
    data = publisher.read_small(root / "source" / path, item["size"])
    require(len(data) == item["size"] and data[:2] == b"MZ" and hashlib.sha256(data).hexdigest() == item["sha256"],
            "SDK pack bytes differ from the supplied specification")
    publisher.write_exclusive(out / path, data)
    return {k: value for k, value in item.items() if k != "size"}


def carry_extensions(package, out, args, publisher, files):
    # Preserve explicitly supplied additional content. Existing stock host,
    # Logic and the reviewed modules are rebuilt. Never shadow a custom pack.
    root = publisher.absolute(package)
    doc = publisher.read_json(publisher.read_small(root / "spec.json", 1024 * 1024))
    publisher.metadata(doc, publisher.SPEC_KEYS, "generation")
    publisher.require((doc["host_abi"], doc["realm"], doc["channel"]) == (publisher.MANAGED_ABI, args.realm, args.channel)
                      and doc["sequence"] < args.sequence and doc["generation"] != args.generation,
                      "Expected an earlier complete package for this realm and channel")
    publisher.records(doc["files"], {"source", "path", "type", "sha256"}, publisher.MANAGED_ABI)
    selected = {r["path"].casefold(): r for r in files}
    for row in doc["files"]:
        name = row["path"]
        publisher.require(name == row["source"], "Expected a canonical package source path")
        existing = selected.get(name.casefold())
        if existing:
            publisher.require((name, row.get("module_id"), row["type"]) ==
                              (existing["path"], existing.get("module_id"), existing["type"]), "Object conflict: " + name)
            if name == SDK_PATH or name.startswith("ManagedModules/OfSdk_") or row["type"] == "media":
                publisher.require(row["sha256"] == existing["sha256"], "Custom object conflict: " + name)
            continue
        target = out / name
        publisher.directory(target.parent)
        with target.open("xb") as dst:
            digest, _ = publisher.digest_file(root / "source" / name, dst)
        publisher.require(row["sha256"] == digest, "Changed custom object: " + name)
        files.append(row)


def prepare_release(out, args, media, publisher):
    files = []
    modules = {"ManagedModules/Logic.dll": ("logic_main", 10)}
    modules.update({f"ManagedModules/{name}.dll": (identifier, priority)
                    for name, identifier, priority, _ in authors.MODULES})
    for path, kind in [("Mods/mod.dll", "host"), *((name, "module") for name in modules),
                       ("UserLibs/Chat.Client.dll", "data"), *((name, "media") for name in media)]:
        digest, size = publisher.digest_file(out / path)
        if not size or path in media and media[path] != (size, digest):
            raise ValueError("Invalid object: " + path)
        row = dict(source=path, path=path, type=kind, sha256=digest)
        if kind == "module":
            row.update(module_id=modules[path][0], priority=modules[path][1])
        files.append(row)
    for package in args.sdk_package:
        files.append(sdk_input(package, out, publisher))
    if args.carry_from:
        carry_extensions(args.carry_from, out, args, publisher, files)
    reviewed = dict(schema=1, realm=args.realm, channel=args.channel, sequence=args.sequence,
                    generation=args.generation, host_abi=publisher.MANAGED_ABI,
                    expires_at=args.expires_at, files=files)
    publisher.metadata(reviewed, publisher.SPEC_KEYS, "generation")
    publisher.records(files, {"source", "path", "type", "sha256"}, publisher.MANAGED_ABI)
    target = args.output.absolute()
    target.mkdir(parents=True, exist_ok=False)
    source = target / "source"
    sums = []
    for row in files:
        name = row["source"]
        destination = source / name
        destination.parent.mkdir(exist_ok=True, parents=True)
        shutil.copyfile(out / name, destination)
        if publisher.digest_file(destination)[0] != row["sha256"]:
            raise ValueError("Object changed during staging: " + name)
        sums.append(row["sha256"] + "  source/" + name)
    (target / "SHA256SUMS.txt").write_text("\n".join(sums) + "\n", encoding="ascii", newline="\n")
    (target / "spec.json").write_text(json.dumps(reviewed, indent=2) + "\n", encoding="ascii", newline="\n")
    print("Unsigned publisher input", target)


def build(args):
    root = Path(shutil.which("dotnet")).resolve().parent
    runtime = (args.runtime or root / "shared/Microsoft.NETCore.App/6.0.36").resolve(strict=True)
    csc = (args.csc or root / "sdk" / subprocess.check_output(
        ["dotnet", "--version"], text=True).strip() / "Roslyn/bincore/csc.dll").resolve(strict=True)
    if not runtime.name.startswith("6.0."):
        raise ValueError("Use the .NET 6 runtime used by the managed host.")
    temporary = LAUNCHER / "Temporary"
    temporary.mkdir(exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="managed-relay-", dir=temporary))
    print("Local candidate", work, flush=True)
    src = work / "src"
    if args.watch_only:
        (src / "mod").mkdir(parents=True)
    else:
        stage(args.upstream.resolve(strict=True), src, args.author_source, args.system_origins)
    if not args.sdk_only:
        stage_screen(args.screen_source or args.author_source / "BilibiliScreenModule", src / "mod/WatchMedia")
    framework = list(base.assemblies(runtime))

    def compile_test(target, sources, *flags):
        options = ["-nologo", "-nostdlib+", "-nullable:enable", "-langversion:latest",
                   f'-out:"{target}"', *flags]
        options.extend(f'-r:"{path}"' for path in framework)
        options.extend(f'"{path}"' for path in sources)
        response = target.with_suffix(".rsp")
        response.write_text("\n".join(options), encoding="utf-8")
        subprocess.run(["dotnet", str(csc), "@" + str(response)], check=True)

    config = {"runtimeOptions": {"tfm": "net6.0", "framework": {
        "name": "Microsoft.NETCore.App", "version": runtime.name}}}
    if args.sdk_only:
        sdk = WORKSPACE / "OF_Mod_SDK"
        test = HERE / "tests/SdkCheck.cs"
        host = work / "SdkCheck.dll"
        host_sources = [src / "mod" / name for name in (
            "RelayModules.cs", "SdkChoices.cs", "ManagedRelease.cs", "PlayerProtocol.cs",
            "ModLoader/LogicLoader.cs", "ModLoader/ILogic.cs")]
        compile_test(host, [*host_sources, test], "-target:exe", "-nullable:annotations")
        host.with_suffix(".runtimeconfig.json").write_text(json.dumps(config), encoding="ascii")
        runtime_sources = [path for area in ("Api", "Runtime")
                           for path in sorted((sdk / "src/OverField.ModSdk" / area).glob("*.cs"))]
        packages = work / "ManagedModules"
        packages.mkdir()
        updated = work / "updated/ManagedModules"
        updated.mkdir(parents=True)
        for dll in [*(packages / (name + ".dll") for name in ("OfSdkPack", "OfSdk_clock", "OfSdk_clock_2")),
                    updated / "OfSdk_clock.dll"]:
            defines = "SDK_CANDIDATE;NET6_0;NET6_0_OR_GREATER;OFSDK_PC"
            if dll.parent == updated:
                defines += ";SDK_UPDATED"
            compile_test(dll, [
                *runtime_sources, sdk / "adapters/Shared/Session.cs", sdk / "adapters/PC/Entry.cs", test],
                "-target:library", "-define:" + defines, f'-r:"{host}"')
        shutil.copyfile(packages / "OfSdk_clock.dll", packages / "OfSdk_wrong.dll")
        subprocess.run(["dotnet", str(host)], check=True, timeout=30)
        return
    # Exercise the staged WorldScreen itself. The broker fixture below replaces it.
    adapter = HERE if args.watch_only else src / "mod"
    surface = work / "WatchSurfaceCheck.dll"
    sources = [src / "mod/WatchMedia" / name for name in ("WorldScreen.cs", "PlaybackSync.cs", "VideoPresentation.cs")]
    sources += [adapter / name for name in ("RelayWatchSurface.cs", "RelayLivePlayer.cs", "RelayWatchVideo.cs")]
    sources += [HERE / "tests/WatchSurfaceFixture.cs", HERE / "tests/WatchSurfaceCheck.cs"]
    compile_test(surface, sources, "-target:exe")
    surface.with_suffix(".runtimeconfig.json").write_text(json.dumps(config), encoding="ascii")
    subprocess.run(["dotnet", str(surface)], check=True, timeout=20)
    if args.watch_only:
        return

    out = work / "candidate"
    for part in ("UserLibs", "Mods", "ManagedModules"):
        (out / part).mkdir(parents=True)
    refs = (args.interop, args.melon, out / "UserLibs")
    compiler = ("dotnet", csc, work, framework, refs)
    base.compile_project(*compiler, src / "服务器/Chat.Client/Chat.Client.csproj",
                         out / "UserLibs/Chat.Client.dll", version="1.0.0")
    host = out / "Mods/mod.dll"
    media_refs = [args.interop / f"UnityEngine.{name}Module.dll" for name in ("Audio", "Video", "Physics")]
    base.compile_project(*compiler, src / "mod/mod.csproj", host, extra=media_refs, version="1.0.0",
                         revision="1ff9d52.ui." + AUTHOR_REVISION)
    base.compile_project(*compiler, src / "Logic/Logic.csproj",
                         out / "ManagedModules/Logic.dll", extra=(host,), version="1.0.8", revision=AUTHOR_REVISION)
    authors.compile_modules(args.author_source, src, out, base, compiler, replace, MOBILE)
    # Compile the host facade and the Logic transport separately just as in
    # the game. Only Unity APIs are replaced by a headless test fixture.
    fixture = work / "RelayFixture.dll"
    client = sorted((src / "服务器/Chat.Client").glob("*.cs"))
    protocol = sorted((src / "服务器/Chat.Protocol").glob("*.cs"))
    sources = [src / "mod" / (name + ".cs") for name in
               ("ManagedHost", "ManagedRelease", "ManagedHost.Relay", "PlayerProtocol",
                "PlayerSession", "LauncherRoleControl", "RelayLink", "RelaySocket", "RelayEmoji",
                "RelayModules", "SdkChoices", "RelayLayout", "RelayWatch", "RelayLivePlayer", "RelayWatchVideo", "RelayDash", "RelayDashSource", "WatchMedia/DashMedia",
                "WatchMedia/BilibiliSource", "WatchMedia/PlaybackSync",
                "WatchMedia/VideoPresentation", "st/NetChater")]
    sources += [src / "mod" / item.name for folder in ("Live", "Playback")
                for item in sorted((HERE / folder).glob("*.cs"))]
    sources += [src / "mod/WatchMedia" / name for name in
                ("MediaPlaylist.cs", "TimelineInteraction.cs", "PlaylistPlayback.cs",
                 "BilibiliPaths.cs", "EpisodePagination.cs", "PlaylistLibrary.cs")]
    sources += sorted((src / "mod/Network").glob("*.cs"))
    sources += [path for path in client + protocol if path.name not in ("ChatClient.cs", "LineReader.cs")]
    sources += [HERE / "tests/HostFixture.cs"]
    sources += [src / "MemorialPlacementModule" / name for name in ("MemorialConfig.cs", "MemorialResources.cs")]
    json_lib = shutil.copyfile(args.melon / "Newtonsoft.Json.dll", work / "Newtonsoft.Json.dll")
    compile_test(fixture, sources, "-target:library", f'-r:"{json_lib}"')
    test = work / "RelayCheck.dll"
    # The namespaced transport is the same Chat.Client code used by the
    # Android session. Only move its import; do not replace the session logic.
    mobile = (MOBILE / "EmojiSession.cs").read_text(encoding="utf-8-sig")
    mobile = replace(mobile, "using Chat.Client;", """#nullable disable
using System;
using System.Collections.Generic;
using System.Linq;
using System.Threading;
using System.Threading.Tasks;
using Logic.Network.Transport;""")
    resources = (MOBILE / "EmojiResources.cs").read_text(encoding="utf-8-sig")
    valid = resources[resources.index("    internal static bool ValidHash"):resources.index("    internal static bool ValidFile")]
    (work / "MobileSession.cs").write_text(mobile + "\ninternal static class EmojiResources {\n" + valid + "}\n", encoding="utf-8")
    sources = client + [src / "服务器/Chat.Protocol/LineReader.cs",
                        work / "MobileSession.cs", HERE / "tests/EmojiPair.cs",
                        src / "Logic/Network/BusinessNetworkRuntime.cs", HERE / "tests/RelayCheck.cs"]
    compile_test(test, sources, "-target:exe", "-define:LOGIC_NETWORK_TRANSPORT", f'-r:"{fixture}"')
    test.with_suffix(".runtimeconfig.json").write_text(json.dumps(config), encoding="ascii")
    if args.output:
        publisher = load_publisher()
        if args.media_zip:
            include_media(args.media_zip, out)
            media = MEDIA
        else:
            media = reviewed_emoji(args.emoji_source, out, publisher)
    subprocess.run(["dotnet", str(test), *([str(out)] if args.output else [])], check=True, timeout=60)
    if args.boards:
        subprocess.run([sys.executable, "-B", HERE / "tests/board_check.py", work,
                        "--author-source", args.author_source], check=True, timeout=90)
    print("Verified PC relay components", out)
    if args.output:
        prepare_release(out, args, media, publisher)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--upstream", type=Path, default=REBUILD / ".local/managed-mod/exact-source")
    parser.add_argument("--screen-source", type=Path, help="Override the pinned author BilibiliScreenModule directory")
    parser.add_argument("--watch-only", action="store_true", help="Only run the offline Unity screen lifecycle check")
    parser.add_argument("--sdk-only", action="store_true", help="Test independent PC packs with the local OF_Mod_SDK")
    parser.add_argument("--author-source", type=Path, default=AUTHOR, help="Root of the pinned 60484ca source files")
    parser.add_argument("--system-origins", type=Path, default=EXAMPLE_ORIGINS,
                        help="Reviewed DNS:port list compiled into the host. Defaults to the non-routable example.")
    parser.add_argument("--boards", action="store_true", help="Run PC/Android board and game interoperability on loopback (requires .NET 9)")
    parser.add_argument("--interop", type=Path, default=MELOADER / "Il2CppAssemblies")
    parser.add_argument("--melon", type=Path, default=MELOADER / "net6")
    parser.add_argument("--runtime", type=Path)
    parser.add_argument("--csc", type=Path)
    parser.add_argument("--output", type=Path, help="New directory for unsigned spec.json and reviewed source/")
    parser.add_argument("--media-zip", type=Path, help="Legacy two-PNG fixture only, instead of the 15 author stickers")
    parser.add_argument("--emoji-source", type=Path, default=EMOJI, help="Reviewed 4e package containing the 15 stickers")
    parser.add_argument("--sdk-package", type=Path, action="append", default=[],
                        help="SDK Build-PC package directory. Repeat for distinct independent packs.")
    parser.add_argument("--carry-from", type=Path, help="Preserve other modules and media from an earlier complete package")
    parser.add_argument("--realm", default="ofsf")
    parser.add_argument("--channel", default="stable")
    parser.add_argument("--sequence", type=int)
    parser.add_argument("--generation")
    parser.add_argument("--expires-at", type=int, help="Unix seconds. Defaults to the first stable release's expiry.",
                        default=1812463511)
    args = parser.parse_args()
    if (args.watch_only or args.sdk_only) and (args.output or args.boards or args.watch_only and args.sdk_only):
        parser.error("Choose a single isolated test, without boards or release output.")
    if not args.output and (args.sdk_package or args.carry_from or args.media_zip):
        parser.error("Use --output to include release inputs.")
    if args.output and (not args.generation or not args.sequence or args.sequence <= 1 or args.output.exists()):
        parser.error("Use a new output folder, a generation ID and a sequence greater than the first stable release.")
    build(args)
