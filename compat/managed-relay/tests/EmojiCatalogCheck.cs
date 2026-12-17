global using System;
global using System.Collections.Generic;
global using System.IO;
global using System.Linq;
global using System.Threading;
global using System.Threading.Tasks;
using System.Security.Cryptography;
using System.Text.Json.Nodes;
using Chat.Protocol;
using OFAndroidRealm.ModEdition;
using Ofsf.ManagedMod;

static void Check(bool condition, string what)
{
    if (!condition) throw new InvalidDataException(what);
}

try
{
// All data, including the app cache and the throwaway fixture proof, goes
// under a new scratch directory. Never use a publisher key or a live realm.
var input = JsonNode.Parse(File.ReadAllBytes(Path.Combine(args[0], "spec.json")))!.AsObject();
var root = Path.Combine(args[1], "fixture");
var cache = Path.Combine(args[1], "android");
var objects = new JsonArray();
var original = new JsonArray();
var byHash = new Dictionary<string, byte[]>();
foreach (var row in input["files"]!.AsArray())
{
    var obj = row!.DeepClone().AsObject();
    string path = (string)obj["path"]!;
    Check(!Path.IsPathRooted(path) && !path.Contains('\\') && path.Split('/').All(segment =>
        segment.Length > 0 && segment is not ("." or "..") && segment.All(c =>
            char.IsAsciiLetterOrDigit(c) || c is '.' or '_' or '-')), "unsafe fixture path");
    string target = Path.Combine(root, path);
    Directory.CreateDirectory(Path.GetDirectoryName(target)!);
    var data = File.ReadAllBytes(Path.Combine(args[0], "source", path));
    File.WriteAllBytes(target, data);
    Check(EmojiValidation.Hash(data) == (string)obj["sha256"]!, "candidate hash mismatch");
    obj.Remove("source");
    obj["size"] = data.Length;
    objects.Add(obj);
    if (!path.EndsWith(".jpg", StringComparison.Ordinal)) original.Add(obj.DeepClone());
    if ((string)obj["type"]! == "media") byHash.Add(EmojiValidation.Hash(data), data);
}
int sdk = objects.Count(item => (string?)item?["module_id"] == "ofsf_sdk_pack");
Check(sdk is 0 or 1 && objects.Count == original.Count + 15 &&
      (original.Count - sdk is 10 or 13) && byHash.Count == 15,
      "unexpected candidate layout");
foreach (var name in new[] { "test_smile.png", "test_angry.png" })
{
    var file = "Resources/emoji/" + name;
    var bytes = File.ReadAllBytes(Path.Combine(args[2], "source", file));
    var hash = EmojiValidation.Hash(bytes);
    byHash.Add(hash, bytes);
    original.Add(new JsonObject { ["path"] = file, ["size"] = bytes.Length, ["sha256"] = hash, ["type"] = "media" });
}
using var key = ECDsa.Create(ECCurve.NamedCurves.nistP256);
var point = key.ExportParameters(false).Q;
string publicKey = "04" + Convert.ToHexString(point.X!).ToLowerInvariant() + Convert.ToHexString(point.Y!).ToLowerInvariant();
var now = DateTimeOffset.UtcNow.ToUnixTimeSeconds();
SignedEmojiCatalog Fixture(int sequence, JsonArray files)
{
    var manifest = new JsonObject {
        ["realm"] = "fixture", ["channel"] = "offline", ["host_abi"] = (string)input["host_abi"]!,
        ["release_id"] = "offline-" + sequence, ["sequence"] = sequence, ["schema"] = 1,
        ["issued_at"] = now, ["expires_at"] = now + 120, ["objects"] = files.DeepClone()
    };
    var raw = System.Text.Encoding.UTF8.GetBytes(manifest.ToJsonString());
    string proof = Convert.ToHexString(key.SignData(raw, HashAlgorithmName.SHA256,
        DSASignatureFormat.IeeeP1363FixedFieldConcatenation)).ToLowerInvariant();
    File.WriteAllBytes(Path.Combine(root, "manifest.json"), raw);
    File.WriteAllText(Path.Combine(root, "manifest.sig"), proof);
    return SignedEmojiCatalog.Verify("fixture", "offline", publicKey, proof, raw);
}

int reads = 0;
Task<byte[]> Read(EmojiResources.Entry entry)
{
    ++reads;
    return Task.FromResult(byHash[entry.Hash]);
}
var old = Fixture(3, original);
var store = new EmojiResources(cache);
var previous = await store.SyncSignedAsync(old, Read, CancellationToken.None);
Check(previous.Count == 2 && reads == 2, "previous PNGs");
var current = Fixture(4, objects);
var desktop = ManagedRelease.Read(root, "fixture", "offline", EmojiValidation.Hash(
    File.ReadAllBytes(Path.Combine(root, "manifest.json"))), publicKey, Path.Combine(root, "Mods/mod.dll"));
Check(desktop.Emoji.Length == 15 && desktop.Emoji.All(item => item.Path.EndsWith(".jpg")), "PC catalog");
foreach (var item in desktop.Emoji)
    Check(EmojiValidation.TryValidate(item.VerifyAndRead(), out _), "PC validation " + item.Path);
EmojiTextureCheck.Run(desktop.Emoji);
var synced = await store.SyncSignedAsync(current, Read, CancellationToken.None);
Check(reads == 17 && synced.Count == 15 && !synced.Any(item => previous.Any(test => item.Hash == test.Hash)),
      "15 Android downloads replace both test PNGs");
Check(synced.Select(item => item.Hash).SequenceEqual(desktop.Emoji.Select(item => item.Sha256)), "identical order and IDs");
var reopened = new EmojiResources(cache, store.Marker);
Check(reopened.LoadCache().Count == 15, "restart");
await reopened.SyncSignedAsync(current, Read, CancellationToken.None);
Check(reads == 17, "warm cache");
try { Fixture(4, original).CheckSequence(store.Marker); throw new Exception("conflicting sequence allowed"); }
catch (InvalidDataException) { }
var image = Path.Combine(cache, synced.Last().Hash + ".image");
File.WriteAllBytes(image, new byte[] { 1, 2, 3 });
Check(reopened.LoadCache().Count == 14, "corruption must remove one image");
await reopened.SyncSignedAsync(current, Read, CancellationToken.None);
Check(reads == 18 && reopened.LoadCache().Count == 15, "only damaged image reloaded");
Console.WriteLine("PASS PC / Android: 15 identical emoji IDs, 2 retired, restart, conflicting sequence and cache repair");
}
catch (Exception error)
{
    Console.Error.WriteLine(error);
    Environment.ExitCode = 1;
}

// No network or account code is used for this fixture.
namespace OFAndroidRealm.ModEdition
{
    internal static class RealmAccount
    {
        internal static Task<(int Status, byte[] Body)> RequestAsync(Uri root, byte[] pin, string path, object body, int limit,
            CancellationToken token = default)
            => throw new NotSupportedException();
        internal static bool Validate(object cert, object errors, byte[] pin) => false;
    }
}
