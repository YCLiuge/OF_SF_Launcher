#nullable enable
using System;
using System.Collections.Generic;
using UnityEngine;
using Object = UnityEngine.Object;

namespace Ofsf.ManagedMod;

// Owned by one verified release on the Unity thread. A managed dictionary alone
// cannot keep unbound Unity assets alive across Resources.UnloadUnusedAssets.
internal sealed class RelayEmojiImages : IDisposable
{
    private sealed class Entry
    {
        internal readonly byte[] Bytes;
        internal Texture2D? Texture;
        internal Sprite? Icon;
        internal Entry(byte[] bytes) => Bytes = bytes;

        internal void ClearIcon()
        {
            if (Icon != null) Object.Destroy(Icon);
            Icon = null;
        }
    }

    private readonly Dictionary<string, Entry> entries = new(StringComparer.Ordinal);
    internal int Count => entries.Count;
    internal IEnumerable<string> Keys => entries.Keys;
    internal bool Add(string hash, byte[] verified) => entries.TryAdd(hash, new Entry(verified));

    internal Texture2D? TextureFor(string hash)
    {
        if (!entries.TryGetValue(hash, out var entry)) return null;
        if (entry.Texture != null) return entry.Texture;
        // Unity's destroyed-object null check also covers an explicit native
        // unload. In that case discard the sprite bound to the old texture.
        entry.ClearIcon();
        var texture = new Texture2D(2, 2, TextureFormat.RGBA32, false);
        try
        {
            texture.hideFlags = HideFlags.HideAndDontSave;
            if (!ImageConversion.LoadImage(texture, entry.Bytes, true)) return null;
            entry.Texture = texture;
            return texture;
        }
        finally
        {
            if (entry.Texture == null && texture != null) Object.Destroy(texture);
        }
    }

    internal Sprite? SpriteFor(string hash)
    {
        var texture = TextureFor(hash);
        if (texture == null) return null;
        var entry = entries[hash];
        if (entry.Icon != null && entry.Icon.texture == texture) return entry.Icon;
        entry.ClearIcon();
        var icon = Sprite.Create(texture, new Rect(0, 0, texture.width, texture.height),
            new Vector2(.5f, .5f), 100f, 0, SpriteMeshType.FullRect);
        if (icon != null)
        {
            icon.hideFlags = HideFlags.HideAndDontSave;
            entry.Icon = icon;
        }
        return icon;
    }

    public void Dispose()
    {
        foreach (var entry in entries.Values)
        {
            entry.ClearIcon();
            if (entry.Texture != null) Object.Destroy(entry.Texture);
        }
        entries.Clear();
    }
}
