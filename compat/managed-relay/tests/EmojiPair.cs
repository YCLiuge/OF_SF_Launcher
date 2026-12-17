using System;
using System.IO;
using System.Net;
using System.Net.Sockets;
using System.Text;
using System.Text.Json;
using System.Threading;
using System.Threading.Tasks;
using Chat.Protocol;
using Logic.Network.Transport;
using Ofsf.ManagedMod;
using Mobile = OFAndroidRealm.ModEdition;

// Drive the PC compatibility proxy on its TLS/WSS fixture and a second
// loopback client running the Android session. The simulated relay only
// routes their wire fields, supplies identity, and acknowledges requests.
internal static class EmojiPair
{
    internal static async Task Run(RelayEmoji desktop, Func<string, Task<JsonValue>> readPc,
        Func<string, object, Task> writePc, Func<Func<bool>, Task> until,
        Action<bool, string> check, string hash, CancellationToken token)
    {
        var listener = new TcpListener(IPAddress.Loopback, 0);
        listener.Start();
        try
        {
            using var client = new ChatClient();
            var opening = client.ConnectAsync("127.0.0.1", ((IPEndPoint)listener.LocalEndpoint).Port, "手机", token);
            using var peer = await listener.AcceptTcpClientAsync(token);
            var stream = peer.GetStream();
            using var reader = new StreamReader(stream, new UTF8Encoding(false));
            async Task<JsonValue> ReadMobile(string verb)
            {
                string? frame = await reader.ReadLineAsync().WaitAsync(token);
                check(frame != null && frame.StartsWith(verb + " ", StringComparison.Ordinal), "Android " + verb);
                return JsonValue.Parse(frame![(verb.Length + 1)..]);
            }
            async Task WriteMobile(string verb, object body) => await stream.WriteAsync(
                Encoding.UTF8.GetBytes(verb + " " + JsonSerializer.Serialize(body) + "\n"), token);
            await WriteMobile("WELCOME", new { server = "test", maxLine = 131072 });
            var hello = await ReadMobile("HELLO");
            await WriteMobile("OK", new { id = hello.GetInt64("id"), nick = "手机", sessionId = "phone",
                channels = new[] { "128" } });
            await opening;
            using var phone = new Mobile.EmojiSession(client, "128", token, bound: true);
            foreach (bool fromPc in new[] { true, false })
            foreach (var tab in new[] { EmojiTab.Nearby, EmojiTab.World, EmojiTab.Private })
            {
                var scope = (Mobile.EmojiScope)(int)tab;
                bool direct = tab == EmojiTab.Private;
                string command = direct ? "EMOJIPRIVATE" : "EMOJI";
                string from = fromPc ? "甲" : "手机", to = fromPc ? "手机" : "甲";
                uint uid = fromPc ? 101u : 205u;
                var sent = fromPc ? desktop.Send(tab, hash, to) : phone.SendAsync(scope, hash, to);
                var request = fromPc ? await readPc(command) : await ReadMobile(command);
                check(request.GetString("hash") == hash && request.GetInt64("fromUid") == null,
                    "no client-supplied sender identity");
                if (direct)
                {
                    check(request.GetString("channel") == null && request.GetString("to") == to, "private destination");
                    var message = new { from, to, hash = request.GetString("hash") };
                    if (fromPc) await WriteMobile("EMOJIPRIVATEMSG", message);
                    else await writePc("EMOJIPRIVATEMSG", message);
                }
                else
                {
                    check(request.GetString("channel") == "128" && request.GetString("to") == null, "public destination");
                    var message = new { from, fromUid = uid, channel = request.GetString("channel"),
                        name = request.GetString("name"), hash = request.GetString("hash") };
                    await writePc("EMOJIMSG", message);
                    await WriteMobile("EMOJIMSG", message);
                }
                var receipt = new { id = request.GetInt64("id") };
                if (fromPc) await writePc("OK", receipt);
                else await WriteMobile("OK", receipt);
                check(await sent == "", "paired send accepted");
                Mobile.EmojiPost? mobile = null;
                await until(() => phone.Read(out mobile));
                check(mobile!.Scope == scope && mobile.From == from && mobile.Hash == hash &&
                    mobile.FromUid == (direct ? 0 : uid) && mobile.InTab(scope, "手机", "甲"),
                    "Android receives both directions in correct tab");
                if (fromPc && direct)
                {
                    check(desktop.Next() == null, "private sender receives only ACK");
                    continue;
                }
                EmojiPost? pc = null;
                await until(() => (pc = desktop.Next()) != null);
                check(pc!.Tab == tab && pc.From == from && pc.Hash == hash &&
                    pc.FromUid == (direct ? 0 : uid) && pc.InTab(tab, "甲", "手机"),
                    "PC receives both directions in correct tab");
            }
            check(!phone.Read(out _) && desktop.Next() == null, "no duplicate previews");
            Console.WriteLine("PASS PC and Android emoji sessions both directions, nearby/world/private");
        }
        finally { listener.Stop(); }
    }
}
