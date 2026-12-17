#nullable enable
using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;

namespace Ofsf.ManagedMod;

// One bounded file per publishing identity. Only launch and explicit choices
// touch the filesystem. Menu refreshes read the in-memory snapshot.
internal sealed class SdkChoices
{
    private const string Changed = "?";
    private const int MaxBytes = 64 * 1024;
    private readonly string scope;
    private readonly string file;
    private Dictionary<string, string> records = new(StringComparer.Ordinal);
    internal bool Available { get; private set; }

    private static string Hash(string text) => Convert.ToHexString(SHA256.HashData(Encoding.UTF8.GetBytes(text)));

    // These three settings were checked by ManagedRelease.Read. A new release,
    // network endpoint or game channel must not reset an unchanged approval.
    internal SdkChoices(string root, string realm, string channel, string key, IEnumerable<ReleaseItem> packs)
    {
        if (!Path.IsPathFullyQualified(root) || key.Length != 130 || !key.StartsWith("04", StringComparison.Ordinal) ||
            !key.All(Uri.IsHexDigit)) throw new InvalidDataException("Missing SDK choice scope.");
        scope = Hash("v1\n" + Proto.Id(realm) + "\n" + Proto.Id(channel) + "\n" + key.ToLowerInvariant());
        file = Path.Combine(root, "OverField", "ModChoices", scope + ".json");
        var current = packs.ToDictionary(item => item.Module!, StringComparer.Ordinal);
        Update(data =>
        {
            bool changed = false;
            foreach (string id in data.Keys.ToArray())
            {
                if (!current.TryGetValue(id, out var item)) changed |= data.Remove(id);
                else if (data[id] != Changed && data[id] != Approval(item))
                {
                    // Retire the former hash immediately, including when the
                    // next launch rolls back before this one is confirmed.
                    data[id] = Changed;
                    changed = true;
                }
            }
            return changed;
        });
    }

    private string Approval(ReleaseItem item) => Hash(scope + "\n" + item.Module + "\n" + item.Sha256);
    internal bool Approved(ReleaseItem item) => Available &&
        records.TryGetValue(item.Module!, out var value) && value == Approval(item);
    internal bool Pending(string id) => records.GetValueOrDefault(id) == Changed;

    internal void Remember(ReleaseItem item, bool enabled) => Update(data =>
    {
        if (!enabled) return false; // the revocation is applied first
        data[item.Module!] = Approval(item);
        return true;
    }, enabled ? null : item.Module);

    private void Update(Func<Dictionary<string, string>, bool> edit, string? revoke = null)
    {
        try
        {
            Directory.CreateDirectory(Path.GetDirectoryName(file)!);
            // Re-read under a short lock to preserve unrelated changes made
            // by another running client. Never trust an unreadable snapshot.
            using var guard = File.Open(file + ".off", FileMode.OpenOrCreate, FileAccess.ReadWrite, FileShare.None);
            if (guard.Length > MaxBytes) throw new InvalidDataException();
            // Journal revocations before touching the settings. Even if the
            // JSON file is locked, a disabled pack stays off next launch.
            if (revoke != null)
            {
                guard.Position = guard.Length;
                guard.Write(Encoding.ASCII.GetBytes(revoke + "\n"));
                guard.Flush(true);
            }
            var data = Read();
            bool revoked = false;
            if (guard.Length != 0)
            {
                guard.Position = 0;
                using var reader = new StreamReader(guard, Encoding.ASCII, false, 1024, true);
                while (reader.ReadLine() is string id) revoked |= data.Remove(Proto.Id(id));
            }
            if (edit(data) || revoked) Save(data);
            if (guard.Length != 0) guard.SetLength(0);
            records = data;
            Available = true;
        }
        catch (Exception)
        {
            Available = false;
            records.Clear();
        }
    }

    private Dictionary<string, string> Read()
    {
        var data = new Dictionary<string, string>(StringComparer.Ordinal);
        if (!File.Exists(file)) return data;
        using var input = File.Open(file, FileMode.Open, FileAccess.ReadWrite, FileShare.None);
        if (input.Length is < 2 or > MaxBytes) throw new InvalidDataException();
        using var doc = JsonDocument.Parse(input, new JsonDocumentOptions { MaxDepth = 2 });
        foreach (var entry in doc.RootElement.EnumerateObject())
        {
            var value = entry.Value.GetString();
            if (value == null || value != Changed && (value.Length != 64 || !value.All(Uri.IsHexDigit)) ||
                !data.TryAdd(entry.Name, value) || data.Count > 512) throw new InvalidDataException();
        }
        return data;
    }

    private void Save(Dictionary<string, string> data)
    {
        if (data.Count == 0) { File.Delete(file); return; }
        byte[] bytes = JsonSerializer.SerializeToUtf8Bytes(data);
        if (bytes.Length > MaxBytes || data.Count > 512) throw new InvalidDataException();
        string temp = file + "." + Guid.NewGuid().ToString("N");
        try
        {
            using (var output = File.Open(temp, FileMode.CreateNew, FileAccess.Write, FileShare.None))
            {
                output.Write(bytes);
                output.Flush(true);
            }
            File.Move(temp, file, overwrite: true);
        }
        finally { File.Delete(temp); }
    }
}
