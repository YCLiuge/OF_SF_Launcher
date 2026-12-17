"""Stage only the reviewed C# sources of the optional PC modules at 60484ca."""
import hashlib
import xml.etree.ElementTree as ET
from pathlib import Path


# Directory, module_id, priority, SHA-256 of sorted relative names + UTF-8 LF source.
# No binaries, user data, build targets or executable hooks are copied or executed.
# Author sources are extracted by prepare_author_source.py. Arcade has no
# explicit project priority, so it takes the default of 100.
REGISTRY = (
    ("ChineseChessModule", "chinese_chess", 110, "f5b2bf3d0db204aaa687ed99b3b8e8f6890e80dd6e8f5a26601e14ad0a2ce51f", "chess", "联机象棋"),
    ("DrawGuessModule", "draw_guess", 100, "1c004578a87270a283248faac3acc797a264c4be9a7d79e3ee4b7205307360cd", "draw", "频道画架与猜画"),
    ("ArcadeModule", "arcade", 100, "d2d72935445d5c2640cc2d2d3a6bd12a3f06044f706a6d81ca29ea71e8d65f3f", "arcade", "游戏厅 · 消失方块"),
    ("LocalHomeModule", "local_home", 90, "7c1e074664c32842d606ecef9356e3573542941c014ec03f62f7ee6157c88478", "home", "本地家园"),
    ("HomeEditorModule", "home_editor", 90, "df3d5e8891f19ab53069b369d9ba3a7b4fda09d588e9972e5eca5da8baa59be7", "editor", "家园编辑"),
    ("GameOptimizerModule", "game_optimizer", 50, "dff92911ba395aedb82d28fbaebdbf07f749f1ccfb201f75cc7f6d25d3bb8d37", "perf", "性能优化"),
    ("ChatGuardModule", "chat_guard", 10, "4f3f11cdcbf582e89f82547789fa09a75bb41cb7e9101b20a0db6f7334edcf35", "guard", "聊天防护"),
    ("MapHotUpdateModule", "map_hot_update", 90, "c818ba1a24ffb95a932a1711fb052f3b1b09cf4b7337072992c095a0b5544dfe", "map", "本地地图管理"),
    ("MemorialPlacementModule", "memorial_placement", 100, "1d7e633eec8f38a27360ebac870a7cfe1a711ca5dc92457fd411a6e060c048b3", "memorial", "纪念物摆放"),
    ("OfContractsModule", "ofsf_catalog", 120, "92debd9a3a8d434a9cee791bcfed901eda3bb4ab6aa90132a7aa74746afc49f4", "modules", "控制台模块目录"),
)
MODULES = tuple(row[:4] for row in REGISTRY)


def reviewed(root, digest):
    files = {p.relative_to(root).as_posix(): p.read_text(encoding="utf-8-sig") for p in sorted(root.rglob("*"))
             if p.suffix in (".cs", ".csproj")}
    payload = b"".join(name.encode() + b"\0" + content.encode() + b"\0" for name, content in files.items())
    if hashlib.sha256(payload).hexdigest() != digest:
        raise ValueError("Pinned author module changed: " + root.name)
    return files


def section(text, start, end, replacement=""):
    if text.count(start) != 1:
        raise ValueError("Missing or ambiguous module patch: " + start)
    at = text.index(start)
    return text[:at] + replacement + text[text.index(end, at + len(start)):]


def arcade_selection(mobile):
    source = (mobile / "MobileArcadeSelection.cs").read_text(encoding="utf-8-sig")
    if not source.startswith("#if OFSF_ARCADE\n"):
        raise ValueError("Expected shared arcade selector")
    return "#define OFSF_ARCADE\n" + source


def adapt(module, name, text, replace):
    if name.startswith("Verification/") or name == "BuildMapBundle.Editor.cs":
        return None
    if module == "arcade":
        if "Diagnostics" in name or name == "ArcadeBeaconProbe.cs":
            return None
        if name == "Entry.cs":
            text = replace(text, " ArcadeBeaconProbe.Clear();", "")
        if name == "ArcadeRuntime.cs":
            # Both hosts use the native carry-game view. The developer IMGUI
            # fallback is a fixed 500 x 540 panel over the game controls.
            text = replace(text, 'public void Open() { _visible = true; Send("snapshot"); }',
                           'public void Open() { _native?.OpenCustomRoom(); }')
            text = replace(text, "public void Close() => _visible = false;",
                           'public void Close() { requestedRoom = null; _native?.Hide(); }')
            text = replace(text, "MelonEvents.OnGUI.Subscribe(Draw); ", "")
            text = replace(text, "MelonEvents.OnGUI.Unsubscribe(Draw); ", "")
            text = replace(text, "name == TipMsgCore.i.mainplayername && text.Trim()",
                           "name == TipMsgCore.i.mainplayername && !string.IsNullOrEmpty(text) && text.Trim()")
            text = section(text, " void Draw()", " void Reset()")
            text = replace(text, "bool _visible, _disposed,", "bool _disposed,")
            text = replace(text, "_fall=false; _visible=false;", "_fall=false;")
            text = replace(text, "_client.SessionId); _visible=false;", "_client.SessionId);")
            # A leave ACK starts a directory snapshot during the same frame.
            # Retain only the last explicit browse click while that is busy.
            # No join, start or other mutation is ever retried by this queue.
            text = replace(text, "sealed class ArcadeRuntime", "sealed partial class ArcadeRuntime")
            text = replace(text, 'Send("snapshot", expectedMatch: match);', 'QueueOrSelect(match);')
            text = replace(text, 'if(_pendingLeave.Length>0)', 'ApplyQueuedSelection();\n  if(_pendingLeave.Length>0)')
            # The podium still contains departed players. A late directory
            # update may refresh room rows without reselecting a left match.
            text = replace(text, "if(!staleRoom && (reply || IsMember(state)",
                           "if(!staleRoom && (match.Length == 0 || match != _left) && (reply || IsMember(state)")
    if module == "memorial_placement":
        if name == "MemorialResources.cs":
            return None
        if name == "Entry.cs":
            text = section(text, "            var endpoints =", "            _runtime = new MemorialRuntime",
                           "            var resources = new MemorialResources();\n")
            text = replace(text, "已重新开始下载配置/校验资源", "正在重新校验本代纪念物资源")
    if module == "map_hot_update" and name == "Entry.cs":
        text = replace(text, '() => MelonLogger.Msg("[MapHotUpdate] " + (_runtime?.Status ?? "not_loaded"))',
                       '() => RunCommand("status")')
    if module == "draw_guess":
        if name == "Entry.cs":
            text = section(text, "        // Retire the known predecessor", "        _logic = new MainLogic()")
        if name == "MainLogic.cs":
            text = section(text, '            if (type == "connect")', '            if (type == "host"',
                           '''            if (type == "connect")
            {
                Notice(ChannelReady ? "已连接区服频道 " + _desiredChannel : "请等待同服联机或输入 ofsf relay");
                return;
            }
''')
            text = section(text, "    private void Connect(string host,", "    private void EnterRoom(")
            text = replace(text, "请先 dg connect", "请先使用 ofsf relay 开启同服联机")
            text = replace(text, "    public void Dispose()", '''    private static async Task RemoveEaselAsync(ChatClient client, string channel)
    {
        try { await client.BroadcastBoardAsync(channel, JsonConvert.SerializeObject(new BoardPacket { Kind = "remove" })).ConfigureAwait(false); }
        catch (Exception) { /* Peers also expire boards if the relay has closed. */ }
    }
    public void Dispose()''')
            text = replace(text, "        _disposed = true; Interlocked.Increment(ref _generation);",
                           '''        if (_ownBoard != null && ChannelReady)
            _ = RemoveEaselAsync(_client!, _desiredChannel);
        _disposed = true; Interlocked.Increment(ref _generation);''')
        if name == "PaintingSystem.cs":
            text = section(text, "        private static void Connect()", "        private static void RoomRequest(")
            text = section(text, '            Label(panel, "HostLabel"', '            Label(panel, "NameLabel"',
                           '            Label(panel, "HostLabel", "连接方式", new Vector2(-410, 313), new Vector2(310, 25), 15);\n')
            text = section(text, '            _host = Field(panel, "Host"', '            _nickname = Field(',
                           '            Label(panel, "Relay", "自动跟随当前区服频道", new Vector2(-410, 280), new Vector2(310, 42), 18);\n')
            text = replace(text, 'Button(panel, "连接", new Vector2(475, 280), new Vector2(190, 42), Connect);',
                           'Button(panel, "频道状态", new Vector2(475, 280), new Vector2(190, 42), () => Dispatch("dg connect"));')
    if module == "chinese_chess" and name == "ChessRuntime.cs":
        text = section(text, "            // Log outside the bounded", "            string detail = code switch")
        text = replace(text, 'error.GetType().Name + ": " + error.Message', 'error.GetType().Name')
        text = replace(text, ' + "；详见 MelonLoader 日志"', '')
        # Match Android's authenticated departure handling. A dead guest must
        # not hold the black seat for the rest of the host's connection.
        text = replace(text, '    private Action<BoardChannelMessage>? _boardHandler;', '''
    private string _blackName = "";
    private Action<ChannelEventInfo>? _channelHandler;
    private Action<BoardChannelMessage>? _boardHandler;''')
        text = replace(text, '        shared.BoardMessageReceived += _boardHandler;', '''
        _channelHandler = change => Enqueue(epoch, () =>
        {
            if (change.Type != "leave" || change.Channel != _channel || !Ready) return;
            foreach (var peer in Tables.Values.Where(t => t.Owner != Self && t.Name == change.Nick).ToArray())
                Remove(peer.Owner, true);
            if (_blackName != change.Nick || !Tables.TryGetValue(Self, out var own) || own.Black == "") return;
            own.Black = own.BlackName = _blackName = "";
            Changed(own);
        });
        shared.ChannelEvent += _channelHandler;
        shared.BoardMessageReceived += _boardHandler;''')
        text = replace(text, '        _client.BoardMessageReceived -= _boardHandler;',
                       '        _client.ChannelEvent -= _channelHandler;\n        _client.BoardMessageReceived -= _boardHandler;')
        text = replace(text, 'table.Black = sender;', 'table.Black = sender; _blackName = message.Name;')
        text = replace(text, 'table.Black = ""; table.BlackName = "";', 'table.Black = table.BlackName = _blackName = "";')
        text = replace(text, '        _disposed = true;', '''        if (Ready)
        {
            foreach (var t in Tables.Values.Where(t => t.Owner == Self || t.Black == Self))
                _ = RetireAsync(_client!, _channel, For(t, t.Owner == Self ? "chess_remove" : "leave"));
        }
        _disposed = true;''')
        text = replace(text, '    public void Dispose()', '''    private static async Task RetireAsync(ChatClient client, string channel, Packet packet)
    {
        try { await client.BroadcastBoardAsync(channel, JsonConvert.SerializeObject(packet, JsonSettings)).ConfigureAwait(false); }
        catch (Exception) { /* The connection can have closed while unloading. */ }
    }
    public void Dispose()''')
    if module == "home_editor" and name == "AutoHomeItem.cs":
        text = replace(text, 'string path = "mod储存数据/";', '''readonly string path = Path.Combine(AppContext.BaseDirectory, "UserData", "HomeEditor");
        private string LayoutFile(string name)
        {
            if (string.IsNullOrWhiteSpace(name) || name.Length > 96 ||
                name.IndexOfAny(Path.GetInvalidFileNameChars()) >= 0 || name is "." or "..")
                throw new ArgumentException("请输入有效的家园存档名称");
            return Path.Combine(path, name + ".json");
        }''')
        text = text.replace('path  + msg[1] + ".json"', 'LayoutFile(msg[1])')
        text = text.replace('path + msg[1] + ".json"', 'LayoutFile(msg[1])')
        text = text.replace('path + "Y" + msg[2] + ".json"', 'LayoutFile("Y" + msg[2])')
    if module == "ofsf_catalog":
        if name != "Entry.cs":
            return None
        text = replace(text, 'public sealed class Entry : ILogic', 'public sealed class Entry : ILogic, IServiceProvider')
        text = section(text, "    private CancellationTokenSource?", "    private static IReadOnlyDictionary",
                       '''    public object? GetService(Type type) => type == typeof(IReadOnlyDictionary<string, Action>)
        ? new Dictionary<string, Action> { ["open"] = ListModules } : null;
    public void OnLoad() => MsgUI.i.RegisterCommand("ofcatalog", OnLocalCommand);
    public void OnUnload() => MsgUI.i.RegisterCommand("ofcatalog", TextWriter.Null.WriteLine);
    public void OnUpdate() { }
    private void OnLocalCommand(string[] parts)
    {
        if (parts.Length is 2 or 3 && parts[0] == "module")
            InvokeModule(parts[1], parts.Length == 3 ? parts[2] : "open");
        else ListModules();
    }

''')
        text = section(text, "    private void ListItems()", "    // The existing console")
        text = replace(text, 'Log("ofcatalog module <模块 ID> [动作，默认 open]");', '''
        Log("左 Alt+6 查看本代功能，输入 ofsdk 查看扩展。");
        Log("已加载模块可用 ofcatalog module <模块 ID> [动作，默认 open]。");''')
        text = replace(text, 'var actions = Actions(moduleId);', 'if (action.StartsWith("api-", StringComparison.Ordinal)) return;\n            var actions = Actions(moduleId);')
        text = replace(text, 'actions.Keys.OrderBy', 'actions.Keys.Where(key => !key.StartsWith("api-", StringComparison.Ordinal)).OrderBy')
    return text


def compile_modules(origin, src, out, base, compiler, replace, mobile):
    dotnet, csc, work, framework, refs = compiler
    for directory, module, priority, digest in MODULES:
        root = origin / directory
        files = reviewed(root, digest)
        target = src / directory
        target.mkdir()
        project = target / (directory + ".csproj")
        for name, content in files.items():
            if name.startswith("Verification/"):
                continue
            if name.endswith(".csproj"):
                doc = ET.fromstring(content)
                if doc.findtext("PropertyGroup/ModuleId") != module or int(doc.findtext("PropertyGroup/ModulePriority") or "100") != priority:
                    raise ValueError("Unexpected module identity: " + directory)
                version = doc.findtext("PropertyGroup/Version")
                for group in doc.findall("ItemGroup"):
                    for node in list(group):
                        if node.tag != "Reference" or node.get("Include") == "mod":
                            group.remove(node)
                ET.ElementTree(doc).write(project, encoding="utf-8")
                continue
            content = adapt(module, name, content, replace)
            if content is None:
                continue
            path = target / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8", newline="\n")
        if module == "arcade":
            (target / "ArcadeSelection.cs").write_text(arcade_selection(mobile), encoding="utf-8", newline="\n")
            protocol = (origin / "服务器/Chat.Protocol/ArcadeProtocol.cs").read_text(encoding="utf-8-sig")
            if hashlib.sha256(protocol.encode()).hexdigest() != "cf738a6e053fb98f8a32341d417bcf95c6e3ce4b2e78536468ada17ea5d451d4":
                raise ValueError("Pinned arcade protocol changed")
            (target / "ArcadeProtocol.cs").write_text(protocol, encoding="utf-8", newline="\n")
        if module == "memorial_placement":
            (target / "MemorialResources.cs").write_bytes(Path(__file__).with_name("MemorialResources.cs").read_bytes())
        base.compile_project(dotnet, csc, work, framework, refs, project,
                             out / "ManagedModules" / (directory + ".dll"), extra=(out / "Mods/mod.dll",),
                             version=version, revision="source." + digest)
