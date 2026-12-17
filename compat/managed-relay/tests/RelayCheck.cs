using Ofsf.ManagedMod;
using Logic.Network.Transport;
using Chat.Protocol;
using System;
using System.Buffers.Binary;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.IO.Pipes;
using System.Linq;
using System.Net;
using System.Net.Http;
using System.Net.Security;
using System.Net.Sockets;
using System.Net.WebSockets;
using System.Security.Authentication;
using System.Security.Cryptography;
using System.Security.Cryptography.X509Certificates;
using System.Text;
using System.Text.Json;
using System.Threading;
using System.Threading.Tasks;
using BilibiliScreenModule;

Environment.SetEnvironmentVariable("OFSF_MANAGED_RELEASE_ROOT", "fixture");
using var timeout = new CancellationTokenSource(TimeSpan.FromSeconds(45));
var token = timeout.Token;
int checks = 0;
void Check(bool condition, string what)
{
    if (!condition) throw new InvalidOperationException(what);
    checks++;
}
async Task Reject<T>(Func<Task> action, string what) where T : Exception
{
    try { await action(); }
    catch (T) { Check(true, what); return; }
    throw new Exception("Unexpected success " + what);
}

CheckLayouts();
CheckPlaylist();
void CheckPlaylist()
{
    var pagination = new EpisodePagination();
    pagination.Open(18, 21, false);
    Check(pagination.Page == 2 && pagination.Pages == 3, "author episode page");
    pagination.Refresh(0, true);
    Check(pagination.Page == 2 && pagination.Pages == 3, "keep page during metadata reload");
    pagination.Refresh(5, false);
    Check(pagination.Page == 0 && pagination.Pages == 1, "clamp short collection");
    var folder = Path.Combine(AppContext.BaseDirectory, "test-playlists-" + Guid.NewGuid().ToString("N"));
    var local = new PlaylistLibrary(folder);
    var first = new PlaylistEntry("BV1234567890", 2, "第二集");
    local.Add(first);
    local.Add(first with { Page = 3 });
    local.Move(0, 1);
    local.SavePreset("我的放映");
    local.RemoveAt(0);
    Check(local.Entries.Count == 1 && local.Entries[0] == first, "playlist reorder and remove");
    local = new PlaylistLibrary(folder);
    local.Reload();
    local.LoadPreset("我的放映");
    Check(local.Entries.Count == 2 && local.Entries[0].Page == 3, "reload saved playlist order");
    string file = Path.Combine(folder, "playlists.json");
    File.WriteAllText(file, "invalid external edit");
    try { local.Add(first); throw new Exception("modified playlist overwritten"); }
    catch (InvalidOperationException) { Check(File.ReadAllText(file) == "invalid external edit", "external playlist preserved"); }
    try { local.Reload(); throw new Exception("damaged playlist opened"); }
    catch (InvalidDataException) { Check(local.Entries.Count == 2, "preserve memory after broken playlist"); }
    using var video = new RelayWatchVideo();
    video.ToggleDistanceAudio();
    video.Adjust(230, 200);
    Check(video.DistanceAudio && video.Volume == 200, "range extends only for distance attenuation");
    video.ToggleDistanceAudio();
    Check(!video.DistanceAudio && video.Volume == 100, "return to local volume");
}
void CheckLayouts()
{
    foreach (var (w, h) in new[] { (3840, 2160), (1366, 768), (1024, 600), (800, 480), (720, 1280), (3440, 1440) })
    {
        var layout = RelayLayout.Fit(w, h, 8, 22, w - 24, h - 48);
        foreach (var (width, height) in new[] { (48, 32), (360, 514), (378, 342), (438, 456) })
        {
            foreach (var anchor in new[] { RelayLayout.Home, new RelayPoint(1, 1), new RelayPoint(-1, 2),
                new RelayPoint(float.NaN, float.NegativeInfinity) })
            {
                var at = layout.At(anchor, width, height);
                Check(at.X * layout.Scale >= 8 && at.Y * layout.Scale >= 26 &&
                      (at.X + width) * layout.Scale <= w - 16 && (at.Y + height) * layout.Scale <= h - 22,
                      "dock and panel fit the safe area");
                var restored = layout.At(layout.Position(at, width, height), width, height);
                Check(Math.Abs(at.X - restored.X) < .01f && Math.Abs(at.Y - restored.Y) < .01f, "saved anchor round trip");
            }
        }
    }
    var drag = new RelayDrag();
    Check(!drag.Start(new(50, 17), new(0, 0), 48, 32), "outside input goes through");
    Check(drag.Start(new(14, 17), default, 48, 32) && drag.Move(new(16, 16)) == default && drag.End(),
        "short click toggles menu");
    Check(drag.Start(new(14, 17), default, 48, 32) && drag.Move(new(20, 27)) == new RelayPoint(6, 10) &&
        drag.Move(new(14, 17)) == default && !drag.End(), "drag and return cannot trigger click");
    Check(EmojiDestination.Resolve(false, 2, 88, "乙") == new EmojiDestination(EmojiTab.Nearby, 0, "") &&
        EmojiDestination.Resolve(true, 0, 0, "")?.Tab == EmojiTab.Nearby &&
        EmojiDestination.Resolve(true, 1, 0, "")?.Tab == EmojiTab.World, "native quick and public tabs");
    Check(EmojiDestination.Resolve(true, 2, 77, "乙") != EmojiDestination.Resolve(true, 2, 88, "乙") &&
        EmojiDestination.Resolve(true, 2, 0, "乙") == null && EmojiDestination.Resolve(true, 2, 77, "") == null &&
        EmojiDestination.Resolve(true, 3, 0, "") == null, "private peers are never guessed or downgraded");
}
string testHash = new string('a', 64);
if (args.Length == 1)
{
    var loader = ModLoader.LogicLoader.Instance;
    ReleaseItem Module(string name, string id)
    {
        string path = Path.Combine(args[0], "ManagedModules", name + "Module.dll");
        var bytes = File.ReadAllBytes(path);
        return new ReleaseItem(path, "module", EmojiValidation.Hash(bytes), bytes.Length, id, 100);
    }
    var chess = Module("ChineseChess", "chinese_chess");
    var draw = Module("DrawGuess", "draw_guess");
    Check(ManagedHost.Optional(chess.Module) && !ManagedHost.Optional("logic_main"), "only optional modules are deferred");
    Check(!ManagedHost.Optional(ManagedHost.SdkPack) && ManagedHost.Optional("ofsdk_trail") &&
        !ManagedHost.IsSdkPackEnabled("ofsdk_trail"), "independent SDK packs require a menu activation");
    ManagedHost.ModuleFixture(chess with { Sha256 = new string('0', 64) });
    ManagedHost.TryCommand("ofsf chess");
    Check(!loader.HasModule(chess.Module!), "reject changed module before loading");
    var arcade = Module("Arcade", "arcade");
    var memorial = Module("MemorialPlacement", "memorial_placement");
    ManagedHost.ModuleFixture(chess, draw, arcade, memorial);
    Check(ManagedHost.TryOpenFeature("chess") && !ManagedHost.TryOpenFeature("guard") &&
        !ManagedHost.TryOpenFeature("api-start") && !ManagedHost.TryOpenFeature("watch"), "local SDK feature allowlist");
    var firstChess = loader.GetModule(chess.Module!);
    Check(firstChess?.Visible == true, "chess action opens signed module");
    ManagedHost.TryCommand("ofsf draw");
    Check(!firstChess!.Visible && loader.GetModule(draw.Module!)?.Visible == true, "drawing closes chess cursor capture");
    Check(ManagedHost.TryOpenFeature("arcade") && loader.GetModule("arcade")?.Visible == true &&
        !loader.GetModule("draw_guess")!.Visible, "native arcade closes drawing");
    ManagedHost.TryCommand("ofsf chess");
    Check(firstChess.Visible && !loader.GetModule(draw.Module!)!.Visible && !loader.GetModule("arcade")!.Visible &&
        firstChess == loader.GetModule(chess.Module!),
        "return to the existing chess session");
    ManagedHost.TryCommand("ofsf chess off");
    ManagedHost.TryCommand("ofsf guard");
    Check(!loader.HasModule(chess.Module!) && !loader.HasModule("chat_guard") && loader.HasModule(draw.Module!),
        "explicit unload and no unlisted fallback");
    var stub = new byte[] { 77, 90, 0 };
    string sdk = ManagedHost.SdkPack;
    loader.LoadModuleFromBytes(sdk, stub, 210, sdk);
    var oldEntry = loader.GetModule(sdk)!;
    Check(ManagedHost.SdkMenu().Any(r => r.Label == "table.ready"), "old SDK packs keep command names");
    oldEntry.WithLabels = true;
    var row = ManagedHost.SdkMenu().Single(r => r.Command == "table.ready");
    Check(row.Label.Contains("准备") && ManagedHost.RunMenu(row) && oldEntry.Clicks == 1, "SDK labels and action");
    loader.UnloadModule(sdk);
    Check(!ManagedHost.RunMenu(row), "no stale SDK delegate");
    loader.LoadModuleFromBytes(sdk, stub, 210, sdk);
    Check(ManagedHost.RunMenu(row) && oldEntry.Clicks == 1 && loader.GetModule(sdk)!.Clicks == 1, "resolve new SDK entry");
    ManagedHost.TryCommand("ofsf memorial");
    Check(!loader.HasModule("memorial_placement"), "no memorial activation without published config");
    var prepared = new MemorialPlacementModule.MemorialResources();
    await Reject<InvalidDataException>(() => prepared.PrepareAsync(token), "absent memorial");
    ReleaseItem PlaceAsset(string name, string content)
    {
        string path = Path.Combine(AppContext.BaseDirectory, "mock-" + Guid.NewGuid().ToString("N") + name);
        var bytes = Encoding.UTF8.GetBytes(content);
        File.WriteAllBytes(path, bytes);
        return new ReleaseItem(path, "data", EmojiValidation.Hash(bytes), bytes.Length, null, 0);
    }
    var model = PlaceAsset("model.bundle", "fixture");
    var location = new { scene = "Test", position = new { x = 1, y = 2, z = 3 }, yaw = 90, sha256 = model.Sha256 };
    var config = PlaceAsset("placement.json", JsonSerializer.Serialize(location));
    ManagedHost.MemorialFixture(config, model);
    Check((await prepared.PrepareAsync(token)).BundlePath == model.Path, "signed bundle selection");
    await Reject<InvalidDataException>(() => Task.FromResult(ManagedHost.MemorialBundle(
        "Resources/memorial/../model.bundle", model.Sha256)), "reject unlisted memorial path");
    File.WriteAllText(model.Path, "altered");
    await Reject<InvalidDataException>(() => prepared.PrepareAsync(token), "modified memorial bundle");
    File.WriteAllText(config.Path, "{}");
    await Reject<InvalidDataException>(() => prepared.PrepareAsync(token), "modified memorial config");
    loader.UnloadAll();
    ManagedHost.ModuleFixture();
    var review = Directory.GetFiles(Path.Combine(args[0], "Resources", "emoji"));
    Check(review.Length is 2 or 15, "complete reviewed emoji catalog");
    foreach (string path in review)
    {
        string image = Path.GetFileName(path);
        string name = "Resources/emoji/" + image;
        var data = File.ReadAllBytes(path);
        testHash = EmojiValidation.Hash(data);
        var item = new ReleaseItem(path, "media", testHash, data.Length, null, 0);
        Check(RelayEmoji.IsImage(name, item) && EmojiValidation.TryValidate(item.VerifyAndRead(), out _),
            "reviewed media is valid for Unity and Android");
        Check(!RelayEmoji.IsImage("Resources/other/" + image, item) &&
              !RelayEmoji.IsImage(name, item with { Kind = "data" }) &&
              !RelayEmoji.IsImage(name, item with { Size = EmojiValidation.MaxBytes + 1 }),
              "media kind, folder and size restrictions");
        await Reject<InvalidDataException>(() => Task.FromResult((item with { Sha256 = new string('0', 64) })
            .VerifyAndRead()), "changed media");
    }
}

using var signer = ECDsa.Create(ECCurve.NamedCurves.nistP256);
var req = new CertificateRequest("CN=loopback", signer, HashAlgorithmName.SHA256);
var san = new SubjectAlternativeNameBuilder();
san.AddIpAddress(IPAddress.Loopback);
req.CertificateExtensions.Add(san.Build());
req.CertificateExtensions.Add(new X509EnhancedKeyUsageExtension(new OidCollection { new Oid("1.3.6.1.5.5.7.3.1") }, false));
using var generated = req.CreateSelfSigned(DateTimeOffset.UtcNow.AddDays(-1), DateTimeOffset.UtcNow.AddDays(1));
using var cert = new X509Certificate2(generated.Export(X509ContentType.Pfx));
string pin = Convert.ToHexString(SHA256.HashData(cert.RawData)).ToLowerInvariant();
var server = new TcpListener(IPAddress.Loopback, 0);
server.Start();
var origin = new Uri("wss://127.0.0.1:" + ((IPEndPoint)server.LocalEndpoint).Port + PlayerWire.Path);
string pipeName = "ofsf-mod-control-" + Guid.NewGuid().ToString("N");
using var process = Process.GetCurrentProcess();
var broker = new LauncherRoleControl(@"\\.\pipe\" + pipeName, process.Id, process.StartTime.ToFileTimeUtc());
var link = new RelayLink(origin, "logic_main", pin, broker, () => broker.Generation);
NamedPipeServerStream Pipe() => new NamedPipeServerStream(pipeName, PipeDirection.InOut, 1, PipeTransmissionMode.Byte,
    PipeOptions.Asynchronous | PipeOptions.CurrentUserOnly);
async Task Grant(NamedPipeServerStream pipe, long generation, byte[] ticket)
{
    await pipe.WaitForConnectionAsync(token);
    var request = new byte[6];
    for (int n = 0; n < request.Length;)
    {
        var read = await pipe.ReadAsync(request.AsMemory(n), token);
        if (read == 0) throw new EndOfStreamException();
        n += read;
    }
    Check(request.SequenceEqual(new byte[] {0,0,0,2,1,1}), "broker bind request only");
    var bytes = new byte[46];
    bytes[3] = 42; bytes[4] = 1;
    BinaryPrimitives.WriteInt64BigEndian(bytes.AsSpan(6), generation);
    ticket.CopyTo(bytes,14);
    await pipe.WriteAsync(bytes, token);
    Check(await pipe.ReadAsync(new byte[1], token) == 0, "broker reader released");
}

async Task<WebSocket> Accept(byte[] ticket, bool redirect = false)
{
    var tcp = await server.AcceptTcpClientAsync(token);
    var tls = new SslStream(tcp.GetStream());
    await tls.AuthenticateAsServerAsync(cert).WaitAsync(token);
    using var reader = new StreamReader(tls, Encoding.ASCII, false, 4096, true);
    Check(await reader.ReadLineAsync().WaitAsync(token) == "GET /mod/v1/session HTTP/1.1", "gateway route");
    var headers = new Dictionary<string,string>(StringComparer.OrdinalIgnoreCase);
    while (await reader.ReadLineAsync().WaitAsync(token) is { Length: > 0 } line)
    {
        string[] pair = line.Split(':', 2);
        headers.Add(pair[0], pair[1].Trim());
    }
    Check(headers["Host"] == origin.Authority && headers["Sec-WebSocket-Protocol"] == PlayerWire.Subprotocol &&
          headers["Sec-WebSocket-Version"] == "13" && !headers.ContainsKey("Origin") &&
          !headers.ContainsKey("Authorization"), "handshake headers");
    string accept = Convert.ToBase64String(SHA1.HashData(Encoding.ASCII.GetBytes(headers["Sec-WebSocket-Key"] +
        "258EAFA5-E914-47DA-95CA-C5AB0DC85B11")));
    string reply = redirect ? $"HTTP/1.1 302 Found\r\nLocation: https://{origin.Authority}/other\r\nContent-Length: 0\r\n\r\n" :
        "HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n" +
        $"Sec-WebSocket-Accept: {accept}\r\nSec-WebSocket-Protocol: {PlayerWire.Subprotocol}\r\n\r\n";
    await tls.WriteAsync(Encoding.ASCII.GetBytes(reply), token);
    var ws = WebSocket.CreateFromStream(tls, true, PlayerWire.Subprotocol, Timeout.InfiniteTimeSpan);
    if (redirect) return ws;
    var packet = new byte[64];
    var result = await ws.ReceiveAsync(packet.AsMemory(), token);
    Check(result.MessageType == WebSocketMessageType.Binary && result.EndOfMessage && result.Count == 38 &&
        packet.Take(6).SequenceEqual(new byte[] { 8, 1, 34, 34, 10, 32 }) &&
        packet.Skip(6).Take(32).SequenceEqual(ticket), "OpenRelay only after upgrade");
    return ws;
}

async Task Send(WebSocket peer, byte[] bytes, bool end = true) =>
    await peer.SendAsync(bytes.AsMemory(), WebSocketMessageType.Binary, end, token);

async Task<JsonValue> Read(WebSocket peer, string command)
{
    using var output = new MemoryStream();
    byte[] buffer = new byte[16385];
    int messages = 0;
    while (output.Length == 0 || output.GetBuffer()[output.Length - 1] != 10)
    {
        var piece = await peer.ReceiveAsync(buffer.AsMemory(), token);
        Check(piece.MessageType == WebSocketMessageType.Binary && piece.EndOfMessage && piece.Count is > 0 and <= 16384,
            "bounded binary relay message");
        output.Write(buffer, 0, piece.Count);
        messages++;
    }
    var line = new UTF8Encoding(false, true).GetString(output.ToArray());
    Check(line.IndexOf('\n') == line.Length - 1 && !line.Contains('\r'), "preserved UTF-8 line");
    Check(Wire.TryParse(line.TrimEnd('\n'), out var verb, out var fields, out _) && verb == command, command);
    if (command == "BOARD") Check(messages == 3, "chunked board");
    return fields;
}

async Task Run(string mode, long epoch)
{
    var ticket = RandomNumberGenerator.GetBytes(32);
    using var pipe = Pipe();
    var open = link.OpenAsync("128", token);
    await Reject<InvalidOperationException>(() => link.OpenAsync("128", token), "second simultaneous ticket");
    await Grant(pipe, epoch, ticket);
    using var peer = await Accept(ticket, mode == "redirect");
    // Reading EOF on the pipe can precede the broker continuation which
    // stores the session generation. The upgrade always follows that store.
    Check(broker.Generation == epoch, "broker generation");
    if (mode == "redirect")
    {
        await Reject<InvalidDataException>(() => open.WaitAsync(TimeSpan.FromSeconds(3)), "redirect");
        Check(!server.Pending(), "no redirect");
        return;
    }
    byte[] ready = { 10,7,8,1,42,3,8,128,1 };
    if (mode == "mismatch") ready[7] = 129;
    await Send(peer, ready[..3], false);
    await Send(peer, ready[3..]);
    if (mode == "mismatch")
    {
        await Reject<InvalidDataException>(() => open, "wrong physical channel");
        var close = await peer.ReceiveAsync(new byte[32].AsMemory(), token);
        Check(close.MessageType == WebSocketMessageType.Close, "mismatch before HELLO");
        return;
    }
    using var relay = await open;
    await Reject<InvalidOperationException>(() => link.OpenAsync("128", token), "occupied role");
    using var client = new ChatClient();
    var opening = client.ConnectRelayAsync(relay, "本机测试", token, 10);
    byte[] welcome = Encoding.UTF8.GetBytes("WELCOME {\"server\":\"本机\",\"maxLine\":131072}\n");
    int split = Array.IndexOf(welcome, (byte)0xe6) + 1;
    await Send(peer, welcome[..split]);
    await Send(peer, welcome[split..]);
    var hello = await Read(peer, "HELLO");
    string Json(object value) => JsonSerializer.Serialize(value) + "\n";
    Task Lines(string data) => Send(peer, Encoding.UTF8.GetBytes(data));
    await Lines("OK " + Json(new { id = hello.GetInt64("id"), sessionId = "test", nick = "本机测试", channels = new[] { "128" } }));
    await opening;
    Check(client.Server?.Server == "本机" && client.Nick == "本机测试" && client.Channels.Single() == "128", "PC transport HELLO");
    string hash = new string('d', 64);
    var incoming = new TaskCompletionSource<EmojiMessage>(TaskCreationOptions.RunContinuationsAsynchronously);
    client.EmojiReceived += msg => incoming.TrySetResult(msg);
    var sent = client.SendEmojiAsync("128", hash, "笑脸", token);
    var emoji = await Read(peer, "EMOJI");
    Check(emoji.GetString("channel") == "128" && emoji.GetString("hash") == hash, "emoji hash");
    await Lines("EMOJIMSG " + Json(new { channel = "128", hash, from = "手机", name = "笑脸" }) +
        "OK " + Json(new { id = emoji.GetInt64("id") }) + "PING\n");
    await sent;
    Check((await incoming.Task.WaitAsync(token)).From == "手机", "merged emoji and ACK");
    await Read(peer, "PONG");
    string data = new string('x', 41000);
    var drawing = client.RequestRawAsync("BOARD", JsonSerializer.Serialize(new { data }), token);
    var board = await Read(peer, "BOARD");
    Check(board.GetString("data") == data, "multi-frame board payload");
    await Lines("OK " + Json(new { id = board.GetInt64("id") }));
    await drawing;
    var closed = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
    client.Disconnected += _ => closed.TrySetResult();
    await peer.CloseOutputAsync(WebSocketCloseStatus.PolicyViolation, "", token);
    var result = await peer.ReceiveAsync(new byte[128].AsMemory(), token);
    Check(result.MessageType == WebSocketMessageType.Close, "role closed");
    await closed.Task.WaitAsync(token);
    Check(!link.Busy && !client.IsConnected, "release role");
}

async Task TestHost()
{
    var net = mod.st.NetChater.Instance;
    using var backend = new Logic.Network.BusinessNetworkRuntime();
    net.AttachBackend(backend);
    var character = Il2CppInutan.PlayerSystem.Instance;
    var scene = Il2CppInutan.IHomeSystem.sys!;
    string last = "";
    void Tick() => ManagedHost.Tick(line => last = line);
    async Task Until(Func<bool> ready)
    {
        do { Tick(); if (ready()) return; await Task.Delay(8, token); } while (true);
    }
    void Command(string command) => Check(ManagedHost.TryCommand(command), "Alt+9 " + command);
    async Task<WebSocket> Enter(uint channel, long generation)
    {
        var ticket = RandomNumberGenerator.GetBytes(32);
        using var pipe = Pipe();
        await Until(() => net.IsConnecting);
        await Grant(pipe, generation, ticket);
        var peer = await Accept(ticket);
        await Send(peer, new byte[] { 10,7,8,1,42,3,8,(byte)channel,1 });
        await Send(peer, Encoding.UTF8.GetBytes("WELCOME {\"server\":\"local\",\"maxLine\":131072}\n"));
        var hello = await Read(peer, "HELLO");
        Check(!net.ChannelReady && net.Client == null, "do not expose half-open transport");
        var name = character.NickName;
        Check(hello.GetString("nick") == name, "correct character on HELLO");
        string room = channel.ToString();
        await Send(peer, Encoding.UTF8.GetBytes("OK " + JsonSerializer.Serialize(new {
            id = hello.GetInt64("id"), nick = name, sessionId = "managed", channels = new[] { room }
        }) + "\n"));
        await Until(() => net.IsConnected);
        var list = await Read(peer, "LIST");
        await Send(peer, Encoding.UTF8.GetBytes("OK " + JsonSerializer.Serialize(new {
            id = list.GetInt64("id"), channels = new[] { new { name = room, members = new[] { name } } }
        }) + "\n"));
        await Until(() => net.ChannelReady);
        Check(net.Nick == name && net.DesiredChannel == room && net.Client?.IsConnected == true,
              "usable host proxy after automatic bind and roster");
        return peer;
    }
    async Task BrokerAction(NamedPipeServerStream pipe, byte action)
    {
        await pipe.WaitForConnectionAsync(token);
        var data = new byte[6];
        for (int at = 0; at < data.Length;)
        {
            int n = await pipe.ReadAsync(data.AsMemory(at), token);
            if (n == 0) throw new EndOfStreamException();
            at += n;
        }
        Check(data.SequenceEqual(new byte[] { 0,0,0,2,1,action }), "broker action after relay");
        await pipe.WriteAsync(new byte[] { 0,0,0,10,1,1,0,0,0,0,0,0,0,0 }, token);
        await Until(() => !ManagedHost.RoleInUse);
    }

    // Nothing in this block touches the network. Only a published HTTPS
    // origin with its exact WSS counterpart may select platform trust.
    var authorities = (string[])typeof(RelayLink).GetField("PublicAuthorities",
        System.Reflection.BindingFlags.NonPublic | System.Reflection.BindingFlags.Static)!.GetValue(null)!;
    string authority = authorities.First();
    string selected = "https://" + authority;
    var official = new Uri("wss://" + authority + PlayerWire.Path);
    string changedPort = official.Port == 18444 ? "18445" : "18444";
    void Set(string key, string? value) => Environment.SetEnvironmentVariable(key, value);
    Set("OF_SF_REALM_URL", selected);
    Set("OFSF_MANAGED_REALM", "ofsf");
    Set("OFSF_MANAGED_CHANNEL", "stable");
    Set("OF_SF_REALM", null);
    Set("OF_SF_CERT_SHA256", null);
    Set("OF_SF_CA", null);
    ManagedHost.Fixture(official, null, broker, () => broker.Generation);
    Check(ManagedHost.Following && RelayLink.SystemOrigin(official), "trusted public DNS defaults on without a pin");
    Check(RelaySocket.Tls(null).RemoteCertificateValidationCallback == null, "system verifies name and chain by default");
    Check(RelaySocket.Tls(new byte[32]).RemoteCertificateValidationCallback!(new object(), cert, null,
          SslPolicyErrors.None) == false, "present wrong pin never downgraded to platform trust");
    await Reject<ArgumentException>(() => Task.FromResult(new RelayLink(official, "logic_main", "invalid",
        broker, () => 1)), "malformed explicit pin is not missing");
    foreach (string address in new[] {
        "ws://" + authority + PlayerWire.Path, "wss://someone@" + authority + PlayerWire.Path,
        "wss://" + official.IdnHost + ":" + changedPort + PlayerWire.Path,
        "wss://" + official.IdnHost + PlayerWire.Path,
        "wss://other.invalid:18443" + PlayerWire.Path, "wss://" + authority + "/a/../mod/v1/session",
        "wss://" + authority + "/mod/v1/session/", "wss://" + authority + PlayerWire.Path + "?a=1",
        "wss://" + authority + PlayerWire.Path + "#test" })
        Check(!RelayLink.SystemOrigin(new Uri(address)), "reject endpoint substitution");
    foreach (var (key, value, restore) in new (string, string?, string?)[] {
        ("OF_SF_REALM_URL", null, selected), ("OF_SF_REALM_URL", "https://other.invalid:18443", selected),
        ("OF_SF_REALM_URL", selected + "/", selected), ("OF_SF_REALM_URL", selected + "?x", selected),
        ("OF_SF_REALM_URL", "http://" + authority, selected), ("OF_SF_REALM_URL", selected + "#x", selected),
        ("OF_SF_REALM", "https://other.invalid:18443", null),
        ("OF_SF_CERT_SHA256", pin, null), ("OF_SF_CA", "local.pem", null),
        ("OFSF_MANAGED_WSS_CERT_SHA256", pin, null),
        ("OFSF_MANAGED_REALM", "unrelated", "ofsf"), ("OFSF_MANAGED_CHANNEL", "test", "stable") })
    {
        Set(key, value);
        Check(!RelayLink.SystemOrigin(official), "reject mismatching " + key);
        Set(key, restore);
    }
    Set("OF_SF_REALM_URL", "https://other.invalid:18443");
    ManagedHost.Fixture(new Uri("wss://other.invalid:18443/mod/v1/session"), null, broker, () => broker.Generation);
    Check(!ManagedHost.Following, "unknown origin cannot opt into public trust");
    Set("OF_SF_REALM_URL", null);
    ManagedHost.Fixture(origin, null, broker, () => broker.Generation);
    Command("ofsf relay");
    Check(!ManagedHost.Following, "no same-origin pin, no automatic or manual relay");
    ManagedHost.Fixture(origin, pin, broker, () => broker.Generation);
    Check(ManagedHost.Requested && ManagedHost.Following, "managed same-origin relay defaults on");
    Tick();
    ManagedHost.ElapseRetry();
    Tick();
    Check(!net.IsConnecting && !ManagedHost.RelayBusy, "no ticket for zero channel");
    scene._channelId_k__BackingField = 128;
    character.MainPlayerID = 0;
    Tick();
    ManagedHost.ElapseRetry();
    Tick();
    Check(!net.IsConnecting && !ManagedHost.RelayBusy, "do not bind a nickname without a game role");
    character.MainPlayerID = 101;
    using (var peer = await Enter(128, 21))
    {
        Command("ofsf watch");
        Command("ofsf status");
        Tick();
        Check(last.Contains("128"), "status reports synchronized channel");
        var proxy = net.Client!;
        string hash = testHash;
        using var emoji = new RelayEmoji(proxy, "128", new[] { hash });
        Task Line(string command, object fields) => Send(peer,
            Encoding.UTF8.GetBytes(command + " " + JsonSerializer.Serialize(fields) + "\n"));
        var send = emoji.Send(EmojiTab.World, hash, "");
        var world = await Read(peer, "EMOJI");
        Check(world.GetString("name") == "[mod-emoji:v2:w:]" && world.GetString("hash") == hash &&
              world.GetString("channel") == "128" && world.GetInt64("fromUid") == null, "only relay supplies identity");
        await Line("OK", new { id = world.GetInt64("id") });
        Check(await send == "", "public emoji receipt");
        Check(await emoji.Send(EmojiTab.Private, hash, "甲") != "" &&
              await emoji.Send(EmojiTab.Private, hash, "") != "" &&
              await emoji.Send(EmojiTab.World, new string('b', 64), "") != "", "invalid targets and unknown image");
        var direct = emoji.Send(EmojiTab.Private, hash, "手机");
        var message = await Read(peer, "EMOJIPRIVATE");
        Check(message.GetString("to") == "手机" && message.GetString("hash") == hash &&
              message.GetString("channel") == null, "private payload cannot become a channel post");
        await Line("OK", new { id = message.GetInt64("id") });
        Check(await direct == "", "private emoji receipt");
        await Line("EMOJIPRIVATEMSG", new { from = "手机", to = "别人", hash });
        await Line("EMOJIMSG", new { from = "手机", channel = "129", hash });
        await Line("EMOJIMSG", new { from = "手机", channel = "128", hash = new string('b', 64) });
        await Line("EMOJIMSG", new { from = "手机", channel = "128", hash, name = "[mod-emoji:v2:p:]" });
        await Line("EMOJIPRIVATEMSG", new { from = "手机", to = "甲", hash });
        await Line("EMOJIMSG", new { from = "手机", fromUid = 205, channel = "128", hash, name = "[mod-emoji:v2:n:]" });
        await Line("MSG", new { from = "手机", fromUid = 204, channel = "128", text = "[mod-emoji:v2:w:]" + hash });
        foreach (var expected in new[] { EmojiTab.Private, EmojiTab.Nearby, EmojiTab.World })
        {
            EmojiPost? post = null;
            await Until(() => (post = emoji.Next()) != null);
            Check(post!.Tab == expected && post.From == "手机" && post.Hash == hash, "filtered " + expected);
            Check(post.BubbleRole(101, "甲") == (expected == EmojiTab.Nearby ? 205 : 0),
                "private and legacy peer messages never get a role anchor");
            if (expected == EmojiTab.Private)
                Check(post.InTab(expected, "甲", "手机") && !post.InTab(expected, "甲", "丙") &&
                    !post.InTab(expected, "丁", "") && !post.Public, "private preview only for the selected conversation");
        }
        foreach (long uid in new[] { -1L, 0, 101L, 205L, 4294967296L })
        {
            await Line("EMOJIMSG", new { from = "甲", fromUid = uid, channel = "128", hash, name = "[mod-emoji:v2:w:]" });
            EmojiPost? own = null;
            await Until(() => (own = emoji.Next()) != null);
            Check(own!.BubbleRole(101, "甲") == (uid == 205L ? 0 : 101) && own.Public &&
                own.FromUid == (uid is > 0 and <= uint.MaxValue ? uid : 0), "own echo requires matching role or legacy self");
        }

        await EmojiPair.Run(emoji, command => Read(peer, command), Line, Until, Check, hash, token);

        // Exercise the actual compatibility proxy over the same WSS connection.
        // No Bilibili or media request can leave this fixture.
        const string bvid = "BV1ab23cd45E";
        const string link = "https://www.bilibili.com/video/" + bvid + "/?p=2&extra=private";
        Check(RelayWatch.TryVideo(link, "7", out var parsed, out var part) && parsed == bvid && part == 2,
            "Android-compatible URL and part parsing");
        foreach (string invalid in new[] { "https://b23.tv/abc", link + "&p=1", link.Replace("p=2", "p=0"),
            link.Replace("p=2", "p=1001"), link.Replace("www.", "bad."), link.Replace("https", "http"),
            link.Replace("www.", "user@www."), bvid + "x", "BV1ab23cd45中" })
            Check(!RelayWatch.TryVideo(invalid, "1", out _, out _), "reject invalid video selection");
        using var watch = new RelayWatch(proxy, "128");
        double clock = 1;
        async Task<JsonValue> ScreenRequest(string action)
        {
            var frame = await Read(peer, "SCREEN");
            Check(frame.GetString("channel") == "128" && frame.GetString("action") == action, action);
            return frame;
        }
        Task WaitFor(int version) => Until(() =>
        {
            watch.Tick(clock);
            return watch.State?.Version == version && !watch.Busy;
        });
        long stamp = DateTimeOffset.UtcNow.ToUnixTimeMilliseconds() + 60_000;
        object Snapshot(int version, string owner, string video = "", bool playing = false, int ms = 0,
                        string channel = "128", double width = 4, long live = 0) => new
        {
            channel, version, serverTimeMs = stamp + version, exists = owner != "",
            ownerId = owner, ownerName = "甲", bvid = video, page = video == "" ? 1 : 2, liveRoomId = live,
            positionMs = ms, isPlaying = playing, placement = new { x = 1.5, y = 2.25, z = -3, yaw = 92.5, width }
        };
        Task Ack(JsonValue request, object screen) => Line("OK", new { id = request.GetInt64("id"), screen });
        watch.Tick(clock);
        var first = await ScreenRequest("snapshot");
        await Ack(first, Snapshot(4, "android", bvid, true, 2500));
        await WaitFor(4);
        Check(!watch.Owner && watch.Position(clock + 1) == 3.5, "late join uses owner session ID and server clock");
        watch.TogglePlayback();
        watch.Seek("3");
        watch.Resize("9");
        watch.StepWidth(1);
        watch.Remove();
        await watch.ReleaseAfterPanelFailureAsync();
        Check(!watch.Busy, "viewer cannot control the screen");
        var media = new WatchHttp();
        using var video = new RelayWatchVideo(() => new BilibiliSource(media));
        await Until(() =>
        {
            video.Tick(watch.State, watch.Position(clock), clock);
            return WorldScreen.Current?.Url != null || video.Failed;
        });
        var surface = WorldScreen.Current;
        Check(!video.Failed && surface?.Url != null && !surface.Poster && surface.Playing && surface.Position == 2.5 &&
              surface.Forced && (surface.X, surface.Y, surface.Z, surface.Yaw, surface.Width) == (1.5f,2.25f,-3f,92.5f,4f),
              "Android placement and local player synchronized after resolve");
        Check(video.Entries.Count == 2 && video.Entries[1].Page == 2, "P2 uses parts when the season only contains P1");
        var local = new Uri(surface!.Url!);
        Check(local.IsLoopback && !local.OriginalString.Contains("private"), "media URL stays on loopback");
        using (var http = new HttpClient(new HttpClientHandler { UseProxy = false }))
        using (var request = new HttpRequestMessage(HttpMethod.Get, local))
        {
            request.Headers.Range = new System.Net.Http.Headers.RangeHeaderValue(2, 4);
            request.Headers.Add("GetContentFeatures.DLNA.ORG", "1"); // Windows Media Foundation
            using var response = await http.SendAsync(request, token);
            Check(response.StatusCode == HttpStatusCode.PartialContent && await response.Content.ReadAsStringAsync(token) == "abc"
                && media.Count == 5, "MP4 quality fallback, Range proxy, CDN allowlist and selected part");
        }
        var playback = new PlaybackSync();
        playback.Reset(0);
        Check(playback.ShouldSeek(0, 0, 2.5, true, false, true) && !playback.ShouldSeek(1, 0, 3.5, true, true, false),
            "first synchronization seeks once while native decoder is busy");
        playback.Complete(2);
        Check(!playback.ShouldSeek(10, 3, 10, true, true, false) && !playback.ShouldSeek(11, 4, 11, true, true, false)
            && playback.ShouldSeek(12, 5, 12, true, true, false), "correct sustained playback drift");
        Check(VideoPresentation.TextureSize(3840, 2160, 4096) == (1920, 1080) &&
            VideoPresentation.DisplaySize(4, 640, 480, 1, 1) == (3, 2.25f), "bounded texture and preserved aspect");
        await Line("SCREENMSG", Snapshot(8, "android", bvid, true, 500, "129"));
        await Line("SCREENMSG", Snapshot(8, "android", bvid, true, 500, width: 1_000));
        await Line("SCREENMSG", Snapshot(8, "android", "https://example.invalid/", true, 500));
        await Line("SCREENMSG", Snapshot(3, "android", bvid));
        await Line("SCREENMSG", Snapshot(5, "android", bvid, false, 12500));
        clock++;
        await WaitFor(5);
        video.Tick(watch.State, watch.Position(clock), clock);
        Check(!surface.Playing && surface.Forced && surface.Position == 12.5 && watch.Position(clock + 3) == 12.5 &&
              surface.Url == local.OriginalString, "remote pause and seek, no re-resolve");
        clock += 5;
        watch.Tick(clock);
        var poll = await ScreenRequest("snapshot");
        await Line("SCREENMSG", Snapshot(6, ""));
        await Ack(poll, Snapshot(5, "android", bvid, false, 12500));
        await WaitFor(6);
        video.Tick(watch.State, watch.Position(clock), clock);
        Check(!surface.Exists && media.Closed, "removal cancels media and rejects a stale snapshot");
        // Feed a separate renderer snapshots with a synthetic monotonic clock.
        // A prepared player can stall without raising a native decoder error.
        Chat.Client.ScreenSnapshot FrameState(int version, bool playing, string owner = "android", double width = 4) =>
            new(JsonValue.Parse(JsonSerializer.Serialize(Snapshot(version, owner, bvid, playing, version * 1000, width: width))));
        int attempts = 0;
        var stalled = new WatchHttp();
        using (var renderer = new RelayWatchVideo(() => new BilibiliSource(++attempts == 1 ? stalled : new WatchHttp())))
        {
            var paused = FrameState(1, false);
            renderer.Tick(paused, 1, 0);
            WorldScreen.Current!.SuppressFrames = true;
            await Until(() =>
            {
                renderer.Tick(paused, 1, 0);
                return WorldScreen.Current?.Prepared == true || renderer.Failed;
            });
            renderer.Tick(paused, 1, 60);
            Check(!renderer.Failed && WorldScreen.Current!.Poster, "paused before first frame retains the visible poster");
            renderer.Tick(FrameState(2, true), 2, 61);
            renderer.Tick(FrameState(3, false), 3, 85);
            renderer.Tick(FrameState(4, true), 4, 140);
            renderer.Tick(FrameState(5, true), 5, 169);
            Check(!renderer.Failed && renderer.Status.Contains("第一帧"), "pause resets frame timeout");
            renderer.Tick(FrameState(6, true), 6, 170);
            Check(renderer.Failed && stalled.Closed && WorldScreen.Current is { FailedPoster: true, Url: null },
                "first frame timeout retires media and shows a visible error card");
            renderer.Tick(FrameState(7, false), 7, 171);
            renderer.Tick(FrameState(8, true, width: 7.5), 8, 172);
            Check(renderer.Failed && attempts == 1 && WorldScreen.Current is { FailedPoster: true, Width: 7.5f },
                "resize updates failed screen without reloading a failed download");
            renderer.Dispose(); // Retry button
            var retryState = FrameState(8, true);
            await Until(() =>
            {
                renderer.Tick(retryState, 8, 173);
                return WorldScreen.Current?.Prepared == true || renderer.Failed;
            });
            Check(!renderer.Failed && attempts == 2, "explicit retry loads the current media");
            WorldScreen.Current!.Error = "decoder";
            renderer.Tick(retryState, 8, 174);
            Check(renderer.Failed, "decoder error is recoverable");
            renderer.Tick(FrameState(9, false, "managed"), 9, 175);
            Check(!renderer.Failed && attempts == 3, "new owner can load the same BV and part");
        }
        watch.Create(new Chat.Client.ScreenPlacement(1.5, 2.25, -3, 92.5, 4));
        var create = await ScreenRequest("create");
        Check(create["placement"]["yaw"].AsDouble() == 92.5, "fractional placement preserved");
        await Ack(create, Snapshot(7, "managed"));
        await WaitFor(7);
        Check(watch.Owner, "creating session owns screen");
        video.Tick(watch.State, 0, clock);
        Check(WorldScreen.Current is { Exists: true, Poster: true, FailedPoster: false, Url: null, Width: 4f },
            "unselected channel screen is visible without fetching media");
        var normalized = watch.Select(link, "1");
        Check(normalized is { } chosen && chosen.Bvid == bvid && chosen.Page == 2 &&
              RelayWatch.TryVideo(chosen.Bvid, "3", out _, out int nextPart) && nextPart == 3,
              "selected URL becomes a clean BV and independently editable part");
        var selection = await ScreenRequest("setVideo");
        Check(selection.GetString("bvid") == bvid && selection.GetInt64("page") == 2 &&
            !selection.ToString().Contains("private"), "only BV and part are sent");
        await Ack(selection, Snapshot(8, "managed", bvid));
        await WaitFor(8);
        watch.TogglePlayback();
        await Ack(await ScreenRequest("play"), Snapshot(9, "managed", bvid, true));
        await WaitFor(9);
        watch.Seek("86401");
        Check(!watch.Busy && watch.Notice.Length > 0, "invalid seek rejected locally");
        watch.Seek("5.125");
        var seek = await ScreenRequest("seek");
        Check(seek.GetInt64("positionMs") == 5125, "PC seek in milliseconds");
        await Ack(seek, Snapshot(10, "managed", bvid, true, 5125));
        await WaitFor(10);
        watch.TogglePlayback();
        await Ack(await ScreenRequest("pause"), Snapshot(11, "managed", bvid, false, 5200));
        await WaitFor(11);
        foreach (var bad in new[] { "0", "0.09", "100.1", "NaN", "1e2", "1,5" })
        {
            watch.Resize(bad);
            Check(!watch.Busy && watch.Notice.Length > 0, "invalid width stays local");
        }
        int change = 11;
        async Task Size(double width)
        {
            var resize = await ScreenRequest("resize");
            Check(resize["width"].AsDouble() == width, "shared screen width");
            await Ack(resize, Snapshot(++change, "managed", bvid, false, 5200, width: width));
            await WaitFor(change);
            Check(watch.State!.Placement!.Width == width, "authoritative resize acknowledged");
        }
        watch.StepWidth(1);
        await Size(5);
        watch.Resize("0.1");
        await Size(.1);
        watch.StepWidth(-1);
        Check(!watch.Busy, "width stays above minimum");
        watch.Resize("100");
        await Size(100);
        watch.StepWidth(1);
        Check(!watch.Busy, "width stays below maximum");
        watch.Resize(RelayWatch.DefaultWidth);
        await Size(4);
        Check(WatchPlayback.Time(86400) == "24:00:00", "room time cannot wrap");
        const string episode = "BV1234567890";
        var list = new[] { new PlaylistEntry(bvid, 2, "first"), new PlaylistEntry(episode, 2, "next") };
        watch.TogglePlayback();
        await Ack(await ScreenRequest("play"), Snapshot(++change, "managed", bvid, true, 11000));
        await WaitFor(change);
        watch.CheckEnd(clock, list, false, false, 10, 10);
        watch.CheckEnd(clock, list, true, false, 10, .4);
        Check(!watch.Busy, "buffering and missing frames never advance an episode");
        watch.CheckEnd(clock, list, true, true, 10, 10);
        var deniedEnd = await ScreenRequest("pause");
        await Line("ERR", new { id = deniedEnd.GetInt64("id"), code = "rate_limited" });
        await WaitFor(change);
        watch.CheckEnd(clock, list, true, true, 10, 10);
        Check(!watch.Busy, "no request storm after rate limit");
        clock += 1.5;
        watch.Tick(clock);
        await Ack(await ScreenRequest("snapshot"), Snapshot(change, "managed", bvid, true, 11000));
        await Until(() => {
            watch.Tick(clock);
            watch.CheckEnd(clock, list, true, true, 10, 10);
            return watch.Busy;
        });
        await Ack(await ScreenRequest("pause"), Snapshot(++change, "managed", bvid, false, 11500));
        async Task<JsonValue> After(string verb)
        {
            var readCommand = ScreenRequest(verb);
            await Until(() => { watch.Tick(clock); return readCommand.IsCompleted; });
            return await readCommand;
        }
        var finish = await After("seek");
        Check(finish.GetInt64("positionMs") == 10000, "clamp authoritative clock to the duration");
        await Ack(finish, Snapshot(++change, "managed", bvid, false, 10000));
        await WaitFor(change);
        watch.TogglePlayback(10);
        var rewind = await ScreenRequest("seek");
        Check(rewind.GetInt64("positionMs") == 0, "replay first rewinds");
        await Ack(rewind, Snapshot(++change, "managed", bvid));
        await Ack(await After("play"), Snapshot(++change, "managed", bvid, true));
        await WaitFor(change);
        watch.Automatic = true;
        watch.CheckEnd(clock + 11, list, true, true, 10, 9.95);
        var advance = await ScreenRequest("setVideo");
        Check(advance.GetString("bvid") == episode && advance.GetInt64("page") == 2, "automatic next episode");
        await Ack(advance, Snapshot(++change, "managed", episode));
        await Ack(await After("play"), Snapshot(++change, "managed", episode, true));
        await WaitFor(change);
        watch.Advance(list);
        Check(!watch.Busy, "no wrap at final episode");
        watch.Advance(new[] { list[1], list[0] });
        var previous = await ScreenRequest("setVideo");
        await Line("SCREENMSG", Snapshot(change + 2, "managed", episode, false, 3600));
        await Ack(previous, Snapshot(++change, "managed", bvid));
        await WaitFor(++change);
        Check(watch.State!.Bvid == episode && !watch.Busy, "late selection ack cannot play replacement");
        var custom = new[] { list[0], list[0], list[1] };
        Check(watch.SelectOrder(custom, 0), "select owner's local playlist");
        custom[2] = list[0];
        await Ack(await ScreenRequest("setVideo"), Snapshot(++change, "managed", bvid));
        await WaitFor(change);
        Check(watch.Entries(list).Count == 3 && watch.Entries(list)[2].Bvid == episode, "freeze captured queue");
        watch.Advance(list);
        await Ack(await ScreenRequest("setVideo"), Snapshot(++change, "managed", bvid));
        await Ack(await After("play"), Snapshot(++change, "managed", bvid, true));
        await WaitFor(change);
        Check(watch.Entries(list).Count == 2 && watch.Entries(list)[1] == list[1], "duplicate part consumed once");
        watch.Advance(list);
        await Ack(await ScreenRequest("setVideo"), Snapshot(++change, "managed", episode));
        await Ack(await After("play"), Snapshot(++change, "managed", episode, true));
        await WaitFor(change);
        Check(watch.Entries(list).Count == 1, "last local episode does not wrap");
        Check(watch.PickLive("https://live.bilibili.com/6?test=local"), "public room link");
        var liveCommand = await ScreenRequest("setLive");
        Check(liveCommand.GetInt64("roomId") == 6 && !liveCommand.ToString().Contains("test=local"), "only the numeric room reaches the relay");
        await Ack(liveCommand, Snapshot(++change, "managed", playing:true, live:6));
        await WaitFor(change);
        Check(ReferenceEquals(watch.Entries(list), list), "clear owner queue after source change");
        watch.Seek("3");
        watch.CheckEnd(clock, list, true, true, 1, 1);
        Check(!watch.Busy && watch.Position(clock + 99) == 0, "no live seek, timer or advance");
        watch.TogglePlayback();
        await Ack(await ScreenRequest("pause"), Snapshot(++change, "managed", live:6));
        await WaitFor(change);
        watch.Remove();
        await Ack(await ScreenRequest("remove"), Snapshot(++change, ""));
        await WaitFor(change);
        video.Tick(watch.State, 0, clock);
        Check(WorldScreen.Current == null, "removal releases the standby card");
        watch.Dispose();
        Check(proxy.IsConnected && net.ChannelReady && watch.State == null, "watch exit keeps relay alive");
        async Task BrokenPanel(bool confirmed, int version)
        {
            using var session = new RelayWatch(proxy, "128");
            session.Tick(clock);
            await Ack(await ScreenRequest("snapshot"), Snapshot(version, ""));
            await Until(() => { session.Tick(clock); return session.State != null; });
            session.Create(new Chat.Client.ScreenPlacement(1.5, 2.25, -3, 92.5, 4));
            var pending = await ScreenRequest("create");
            if (confirmed)
            {
                await Ack(pending, Snapshot(version + 1, "managed"));
                await Until(() => { session.Tick(clock); return session.Owner; });
            }
            var cleanup = session.ReleaseAfterPanelFailureAsync();
            session.Dispose();
            var release = await ScreenRequest("remove");
            if (!confirmed) await Ack(pending, Snapshot(version + 1, "managed"));
            await Ack(release, Snapshot(version + 2, ""));
            await cleanup.WaitAsync(token);
            Check(session.State == null && proxy.IsConnected && net.ChannelReady,
                "broken panel releases " + (confirmed ? "owned screen" : "pending creation") + " without closing emoji");
        }
        await BrokenPanel(true, 12);
        await BrokenPanel(false, 14);
        using var legacy = new RelayWatch(proxy, "128");
        legacy.Tick(clock);
        var unsupported = await ScreenRequest("snapshot");
        await Line("ERR", new { id = unsupported.GetInt64("id"), code = "unknown_command" });
        await Until(() => { legacy.Tick(clock); return legacy.Notice.Length > 0; });
        legacy.Tick(clock + 10);
        var after = emoji.Send(EmojiTab.Nearby, hash, "");
        await Line("OK", new { id = (await Read(peer, "EMOJI")).GetInt64("id") });
        Check(legacy.Notice.Contains("未启用") && await after == "", "legacy server stops polling and emoji stays usable");
        var denied = emoji.Send(EmojiTab.Private, hash, "手机");
        var privateFrame = await Read(peer, "EMOJIPRIVATE");
        await Line("ERR", new { id = privateFrame.GetInt64("id"), code = "unknown_command" });
        Check(await denied != "" && !emoji.TextOnly, "unsupported private messages cannot become public");
        var oldSend = emoji.Send(EmojiTab.Nearby, hash, "");
        var oldFrame = await Read(peer, "EMOJI");
        await Line("ERR", new { id = oldFrame.GetInt64("id"), code = "unknown_command" });
        var textFrame = await Read(peer, "MSG");
        Check(textFrame.GetString("text") == "[mod-emoji:v2:n:]" + hash && textFrame.GetString("channel") == "128",
            "legacy Android-compatible public marker");
        await Line("OK", new { id = textFrame.GetInt64("id"), delivered = 1 });
        Check(await oldSend == "" && emoji.TextOnly, "legacy fallback only after explicit rejection");
        await peer.CloseOutputAsync(WebSocketCloseStatus.EndpointUnavailable, "", token);
        await Until(() => !net.IsConnected && !ManagedHost.RelayBusy);
        Check(!proxy.IsConnected && emoji.Next() == null, "old proxy retired before automatic retry");
    }
    // No manual retry or simulated timer advance here.
    using (var peer = await Enter(128, 22))
    {
        var proxy = net.Client!;
        character.MainPlayerID = 102;
        Tick();
        Check(!net.IsConnected && !proxy.IsConnected && net.Client == null, "same name, different role retires socket");
    }
    using (var peer = await Enter(128, 23))
    {
        var proxy = net.Client!;
        scene._channelId_k__BackingField = 129;
        Tick();
        Check(!net.IsConnected && !proxy.IsConnected && net.Client == null, "channel change retires socket and proxy");
        await Reject<InvalidOperationException>(() => ManagedHost.OpenRelayAsync("128", "甲", token), "stale channel");
        character.NickName = "乙";
        Tick();
        await Reject<InvalidOperationException>(() => ManagedHost.OpenRelayAsync("129", "甲", token), "stale role");
    }
    using (var peer = await Enter(129, 24))
    using (var pipe = Pipe())
    {
        Command("ofsf bind");
        Check(!ManagedHost.Following && !net.IsConnected && ManagedHost.RoleInUse, "bind switches to public chat");
        Command("ofsf relay");
        Tick();
        Check(!ManagedHost.Following && last.Contains("revoke"), "public binding in progress is exclusive");
        await BrokerAction(pipe, 1);
    }
    using (var pipe = Pipe())
    {
        Command("ofsf relay");
        Command("ofsf revoke");
        Check(!ManagedHost.Following, "revoke suspends relay before forwarding");
        await BrokerAction(pipe, 2);
    }
    Command("ofsf relay");
    using (var pipe = Pipe())
    {
        await Until(() => net.IsConnecting);
        await pipe.WaitForConnectionAsync(token);
        Command("ofsf relay off");
        await Until(() => !ManagedHost.RelayBusy);
        scene._channelId_k__BackingField = 128;
        Tick();
        ManagedHost.ElapseRetry();
        Tick();
        Check(!ManagedHost.Following && !net.IsConnecting && !server.Pending(), "manual stop survives new channel");
    }
    ManagedHost.Close();
    net.DetachBackend(backend);
}

// Exercise the no-callback policy with a real TLS handshake against a
// matching-name but untrusted local certificate. Do not install a CA.
using (var tcp = new TcpClient())
{
    await tcp.ConnectAsync(IPAddress.Loopback, origin.Port, token);
    using var peer = await server.AcceptTcpClientAsync(token);
    using var remote = new SslStream(peer.GetStream());
    using var local = new SslStream(tcp.GetStream());
    var accept = remote.AuthenticateAsServerAsync(cert);
    var options = RelaySocket.Tls(null);
    options.TargetHost = "127.0.0.1";
    await Reject<AuthenticationException>(() => local.AuthenticateAsClientAsync(options, token),
        "system TLS rejects a matching-name self-signed leaf");
    local.Dispose();
    try { await accept.WaitAsync(token); }
    catch (Exception error) when (error is IOException or AuthenticationException) { }
}
await TestHost();
Check(!PlayerTls.AcceptPinned(cert, null, SslPolicyErrors.None, new byte[32]), "wrong TLS pin");
Check(!PlayerTls.AcceptPinned(cert, null, SslPolicyErrors.RemoteCertificateNameMismatch, Convert.FromHexString(pin)),
    "wrong TLS host");
using (var pipe = Pipe())
{
    var impostor = new LauncherRoleControl(@"\\.\pipe\" + pipeName, process.Id, process.StartTime.ToFileTimeUtc() - 1);
    var pending = impostor.RequestTicketAsync("logic_main", token);
    await pipe.WaitForConnectionAsync(token);
    await Reject<InvalidDataException>(() => pending, "stale broker process creation time");
    Check(await pipe.ReadAsync(new byte[1], token) == 0, "no bytes to unverified broker");
}
await Reject<InvalidOperationException>(() => link.OpenAsync("0", token), "channel zero");
await Reject<InvalidOperationException>(() => link.OpenAsync("0128", token), "ambiguous channel");
await Reject<ArgumentException>(() => Task.FromResult(new RelayLink(origin, "logic_main", null, broker, () => 1)), "missing pin");
await Reject<ArgumentException>(() => Task.FromResult(new RelayLink(new Uri("ws://localhost/mod/v1/session"), "logic_main", pin, broker, () => 1)), "plaintext");
using (var pipe = Pipe())
{
    var pending = link.OpenAsync("128", token);
    await pipe.WaitForConnectionAsync(token);
    link.Stop();
    await Reject<OperationCanceledException>(() => pending, "stop pending broker");
    Check(!link.Busy && !server.Pending(), "cancel without WS");
}
await Run("redirect", 10);
await Run("mismatch", 11);
await Run("ok", 12);
await Run("ok", 13);
link.Stop();
server.Stop();
Console.WriteLine($"PASS {checks} PC .NET 6 broker, TLS, WSS, Chat.Client and watch party assertions");

// Synthetic metadata and bytes. No external HTTP handler is attached.
internal sealed class WatchHttp : HttpMessageHandler
{
    internal int Count;
    internal bool Closed;
    protected override void Dispose(bool disposing) { Closed = true; base.Dispose(disposing); }
    protected override Task<HttpResponseMessage> SendAsync(HttpRequestMessage request, CancellationToken token)
    {
        var uri = request.RequestUri!;
        if (request.Headers.Contains("Cookie") || uri.Scheme != "https" || request.Headers.UserAgent.Count == 0 ||
            request.Headers.Referrer?.AbsoluteUri != "https://www.bilibili.com/") throw new InvalidOperationException();
        if (++Count == 1 && uri.AbsoluteUri == "https://api.bilibili.com/x/web-interface/view?bvid=BV1ab23cd45E")
            return Reply(new { pages = new[] { new { cid = 41 }, new { cid = 42 } },
                ugc_season = new { sections = new[] { new { episodes = new[] { new { bvid = "BV1ab23cd45E" } } } } } });
        if (Count is 2 or 3 && uri.Host == "api.bilibili.com" && uri.Query.Contains(Count == 2 ? "&qn=64&" : "&qn=32&"))
            return Reply(new { format = "flv" });
        if (Count == 4 && uri.Host == "api.bilibili.com" && uri.Query.Contains("&cid=42&qn=16&fnval=1&"))
            return Reply(new { format = "mp4", video_codecid = 7, durl = new[] { new {
                url = "https://bilivideo.com.invalid/private", backup_url = new[] { "https://example.bilivideo.com/private" }
            } } });
        if (Count != 5 || uri.Host != "example.bilivideo.com" || request.Headers.Range?.ToString() != "bytes=2-4")
            throw new InvalidOperationException();
        var content = new StringContent("abc");
        content.Headers.ContentRange = new System.Net.Http.Headers.ContentRangeHeaderValue(2, 4, 9);
        return Task.FromResult(new HttpResponseMessage(HttpStatusCode.PartialContent) { Content = content });
    }
    private static Task<HttpResponseMessage> Reply(object data) => Task.FromResult(new HttpResponseMessage(HttpStatusCode.OK)
    { Content = new StringContent(JsonSerializer.Serialize(new { code = 0, data })) });
}
