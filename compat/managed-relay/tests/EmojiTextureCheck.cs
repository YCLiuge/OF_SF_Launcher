#nullable enable
using Ofsf.ManagedMod;
using UnityEngine;
using Asset = UnityEngine.Object;

// The fixture models Unity asset lifetime, not the renderer. The cache under
// test is compiled directly from the host source and uses all 15 verified JPEGs.
internal static class EmojiTextureCheck
{
    private static void Require(bool ok, string message)
    {
        if (!ok) throw new InvalidDataException(message);
    }

    internal static void Run(ReleaseItem[] catalog)
    {
        string[] hashes = catalog.Select(x => x.Sha256).ToArray();
        // In the old panel, only the four Alt+8 choices held a native reference.
        var old = hashes.Select(_ => new Texture2D(2, 2, TextureFormat.RGBA32, false)).ToArray();
        Asset.UnloadUnusedAssets(old.Take(4));
        Require(old.Count(t => t != null) == 4 && old.Skip(4).All(t => t == null), "baseline 4/15");
        foreach (var texture in old.Take(4)) Asset.Destroy(texture);

        using var images = new RelayEmojiImages();
        foreach (var item in catalog) Require(images.Add(item.Sha256, item.VerifyAndRead()), "register");
        Require(images.Count == 15 && images.Keys.SequenceEqual(hashes) && Asset.Alive == 0, "lazy catalog");
        Require(!images.Add(hashes[0], Array.Empty<byte>()) && images.SpriteFor("absent") == null, "hash isolation");
        var page = hashes.Take(4).Select(h => images.TextureFor(h)!).ToArray();
        Require(Asset.Alive == 4, "only Alt+8 page allocated");
        Asset.UnloadUnusedAssets(page);
        var icons = hashes.Select(h => images.SpriteFor(h)!).ToArray();
        Require(icons.Length == 15 && Asset.Alive == 30 && icons.All(s => s != null), "native 15/15");
        Asset.UnloadUnusedAssets(Array.Empty<Asset>());
        for (int i = 0; i < hashes.Length; ++i)
        {
            var texture = images.TextureFor(hashes[i]);
            Require(texture != null && texture.Hash == hashes[i] && icons[i] != null &&
                ReferenceEquals(icons[i], images.SpriteFor(hashes[i])) &&
                ReferenceEquals(icons[i].texture, texture), "scroll/rebind " + i);
        }
        // Destroy only the texture, leaving an apparently live sprite in the cache.
        Asset.Destroy(icons[4].texture);
        var rebuilt = images.SpriteFor(hashes[4]);
        Require(icons[4] == null && rebuilt != null && rebuilt.texture.Hash == hashes[4], "recover Drink");
        Asset.Destroy(icons[14]);
        Require(images.SpriteFor(hashes[14])?.texture.Hash == hashes[14] && Asset.Alive == 30, "recover Cash");
        RelayEmojiPanel.CheckBubbles(images, hashes[4], hashes[14]);
        images.Dispose();
        Require(Asset.Alive == 0 && images.Count == 0 && images.SpriteFor(hashes[4]) == null, "release");
        Console.WriteLine("PASS Unity lifecycle model: 4/15 baseline, 15/15 rebind, recover texture and sprite, zero leaks");
    }
}

namespace UnityEngine
{
    [Flags] internal enum HideFlags { None = 0, DontUnloadUnusedAsset = 32, HideAndDontSave = 61 }
    internal enum TextureFormat { RGBA32 }
    internal enum SpriteMeshType { FullRect }
    internal readonly record struct Rect(float X, float Y, float W, float H);
    internal readonly record struct Vector2(float X, float Y);

    internal class Object
    {
        private static readonly HashSet<Object> Objects = new();
        protected Object() => Objects.Add(this);
        internal static int Alive => Objects.Count;
        internal HideFlags hideFlags;
        private bool destroyed;
        public static bool operator ==(Object? a, Object? b) =>
            ReferenceEquals(a, b) || ((a is null || a.destroyed) && (b is null || b.destroyed));
        public static bool operator !=(Object? a, Object? b) => !(a == b);
        public override bool Equals(object? other) => ReferenceEquals(this, other);
        public override int GetHashCode() => base.GetHashCode();
        public static void Destroy(Object value)
        {
            if (!Objects.Remove(value)) throw new InvalidOperationException("duplicate destroy");
            value.destroyed = true;
        }
        internal static void UnloadUnusedAssets(IEnumerable<Object> bound)
        {
            foreach (var value in Objects.Except(bound).ToArray())
                if ((value.hideFlags & HideFlags.DontUnloadUnusedAsset) == 0) Destroy(value);
        }
    }

    internal sealed class Texture2D : Object
    {
        internal int width, height;
        internal string Hash = "";
        internal Texture2D(int w, int h, TextureFormat format, bool mipmaps)
        {
            if (mipmaps) throw new InvalidDataException("unneeded mipmaps");
            width = w;
            height = h;
        }
    }

    internal static class ImageConversion
    {
        internal static bool LoadImage(Texture2D texture, byte[] bytes, bool markNonReadable)
        {
            if (!markNonReadable || !Chat.Protocol.EmojiValidation.TryValidate(bytes, out _)) return false;
            texture.Hash = Chat.Protocol.EmojiValidation.Hash(bytes);
            return true;
        }
    }

    internal sealed class Sprite : Object
    {
        internal readonly Texture2D texture;
        private Sprite(Texture2D image) => texture = image;
        internal static Sprite Create(Texture2D image, Rect rect, Vector2 pivot, float pixels, uint extrude,
            SpriteMeshType mesh) => new(image);
    }
}
