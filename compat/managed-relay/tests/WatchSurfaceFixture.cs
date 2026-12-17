#nullable enable
global using System;
global using System.Collections.Generic;
global using System.Linq;
global using System.Threading;
global using System.Threading.Tasks;

// Track explicit deactivation separately from deferred Unity destruction.
namespace UnityEngine
{
    internal class Object
    {
        internal static readonly List<Object> All = new();
        internal bool Destroyed;
        protected Object() => All.Add(this);
        internal static void Destroy(Object item)
        {
            if (item.Destroyed) throw new InvalidOperationException("duplicate destroy");
            item.Destroyed = true;
        }
    }

    internal sealed class Transform
    {
        internal Vector3 position, localScale;
        internal Quaternion rotation;
        internal Transform? Parent;
        internal void SetParent(Transform parent, bool world) => Parent = parent;
    }

    internal sealed class GameObject : Object
    {
        private readonly Dictionary<Type, object> components = new();
        internal readonly Transform transform = new();
        internal string name;
        internal bool Active = true;
        internal GameObject(string name) => this.name = name;
        internal static GameObject CreatePrimitive(PrimitiveType kind)
        {
            var quad = new GameObject("Quad");
            quad.AddComponent<MeshRenderer>();
            quad.AddComponent<Collider>();
            return quad;
        }
        internal T AddComponent<T>() where T : new() => (T)(components[typeof(T)] = new T());
        internal T GetComponent<T>() => (T)components[typeof(T)];
        internal void SetActive(bool enabled) => Active = enabled;
    }

    internal enum PrimitiveType { Quad }
    internal enum TextureFormat { RGBA32 }
    internal enum RenderTextureFormat { ARGB32 }
    internal enum TextureWrapMode { Clamp }
    internal enum FilterMode { Bilinear }
    internal enum AudioRolloffMode { Logarithmic }
    internal record struct Vector3(float X, float Y, float Z);
    internal record struct Quaternion(float Yaw) { internal static Quaternion Euler(float x, float y, float z) => new(y); }
    internal record struct Color(float R, float G, float B, float A) { internal static Color black => new(0, 0, 0, 1); }
    internal record struct Color32(byte R, byte G, byte B, byte A);
    internal static class GL { internal static void Clear(bool depth, bool color, Color value) { } }
    internal static class Time { internal static float unscaledTime; }
    internal static class SystemInfo { internal const int maxTextureSize = 4096; }
    internal sealed class Collider { internal bool enabled = true; }
    internal sealed class MeshRenderer { internal bool enabled = true; internal Material sharedMaterial = null!; }
    internal sealed class Shader { internal static Shader Find(string name) => new(); }
    internal sealed class Material : Object
    {
        internal Texture? mainTexture;
        internal Material(Shader shader) { }
        internal bool HasProperty(string name) => true;
        internal void SetColor(string name, Color value) { }
    }
    internal class Texture : Object
    {
        internal string name = "";
        internal FilterMode filterMode;
        internal TextureWrapMode wrapMode;
    }
    internal sealed class Texture2D : Texture
    {
        internal Texture2D(int width, int height, TextureFormat format, bool mipmaps) { }
        internal void SetPixels32(Color32[] values) { }
        internal void Apply(bool mipmaps, bool discard) { }
    }
    internal sealed class RenderTexture : Texture
    {
        internal int width, height, anisoLevel, antiAliasing;
        internal static RenderTexture? active;
        internal bool useMipMap, autoGenerateMips, useDynamicScale, Released;
        internal RenderTexture(int w, int h, int depth, RenderTextureFormat format) => (width, height) = (w, h);
        internal bool Create() => true;
        internal void Release() => Released = true;
    }
    internal sealed class AudioSource
    {
        internal bool playOnAwake, mute;
        internal int priority;
        internal float spatialBlend, minDistance, maxDistance, volume;
        internal AudioRolloffMode rolloffMode;
    }
}

namespace UnityEngine.Video
{
    internal enum VideoAspectRatio { Stretch }
    internal enum VideoSource { Url }
    internal enum VideoRenderMode { RenderTexture }
    internal enum VideoAudioOutputMode { AudioSource }
    internal sealed class VideoPlayer
    {
        // Preserve the IL2CPP delegate conversions in the staged source.
        internal sealed record EventHandler(Action<VideoPlayer> Callback)
        {
            public static implicit operator EventHandler(Action<VideoPlayer> value) => new(value);
            public static implicit operator Action<VideoPlayer>?(EventHandler? value) => value?.Callback;
        }
        internal sealed record ErrorEventHandler(Action<VideoPlayer, string> Callback)
        {
            public static implicit operator ErrorEventHandler(Action<VideoPlayer, string> value) => new(value);
            public static implicit operator Action<VideoPlayer, string>?(ErrorEventHandler? value) => value?.Callback;
        }
        internal sealed record FrameReadyEventHandler(Action<VideoPlayer, long> Callback)
        {
            public static implicit operator FrameReadyEventHandler(Action<VideoPlayer, long> value) => new(value);
            public static implicit operator Action<VideoPlayer, long>?(FrameReadyEventHandler? value) => value?.Callback;
        }
        internal Action<VideoPlayer, string>? errorReceived;
        internal Action<VideoPlayer>? seekCompleted, prepareCompleted, loopPointReached;
        internal Action<VideoPlayer, long>? frameReady;
        internal bool playOnAwake, skipOnDrop, isLooping, isPrepared, canSetTime = true, waitForFirstFrame, sendFrameReadyEvents;
        internal string url = "";
        internal long frame = -1;
        internal double time, length = 600, frameRate = 60;
        internal uint width = 1920, height = 1080, pixelAspectRatioNumerator = 1, pixelAspectRatioDenominator = 1;
        internal VideoSource source;
        internal VideoAspectRatio aspectRatio;
        internal VideoRenderMode renderMode;
        internal RenderTexture? targetTexture;
        internal VideoAudioOutputMode audioOutputMode;
        internal int controlledAudioTrackCount;
        internal void EnableAudioTrack(int index, bool enabled) { }
        internal void SetTargetAudioSource(int index, AudioSource audio) { }
        internal static bool DelayPrepare, DelayFrame;
        internal int FailStops, StopFailures;
        internal bool Playing;
        internal void Prepare()
        {
            if (DelayPrepare) return;
            isPrepared = true;
            prepareCompleted?.Invoke(this);
        }
        internal void Play() { Playing = true; if (!DelayFrame) frame = 0; }
        internal void Pause() => Playing = false;
        internal void Stop()
        {
            if (FailStops > 0)
            {
                --FailStops;
                ++StopFailures;
                throw new InvalidOperationException("simulated native Stop failure");
            }
            frame = -1;
            Playing = isPrepared = false;
        }
    }
}

namespace BilibiliScreenModule
{
    internal sealed class PlaylistEntry { }
    internal sealed class BilibiliSource : IDisposable
    {
        internal int ActualQuality => 64;
        internal string Status => "空闲";
        internal double DurationSeconds => 600;
        internal IReadOnlyList<PlaylistEntry> Playlist => Array.Empty<PlaylistEntry>();
        internal Task<string?> ResolveAsync(string id, int page, CancellationToken token, int quality) =>
            Task.FromResult<string?>("fixture");
        public void Dispose() { }
    }
    internal static class TimelineInteraction { internal static double ValidDuration(double value) => value; }
}

namespace Chat.Client
{
    internal record ScreenPlacement(double X, double Y, double Z, double Yaw, double Width);
    internal record ScreenSnapshot(int OwnerId, string Bvid, int Page, int LiveRoomId, bool IsPlaying, int Version,
        ScreenPlacement Placement) { internal bool Exists => true; }
}

namespace Ofsf.ManagedMod
{
    internal sealed class LiveClip : IDisposable
    {
        internal string Path => "file:///fixture.mp4";
        internal double Seconds => 1;
        internal int Releases;
        public void Dispose() => ++Releases;
    }
    internal sealed class WatchLive : IDisposable
    {
        internal static WatchLive Current = null!;
        internal readonly Queue<LiveClip> Queue = new();
        internal string Status => "";
        internal bool Finished => false;
        internal WatchLive(int id, string path) => Current = this;
        internal void Start() { }
        internal bool TryTake(out LiveClip? clip) => Queue.TryDequeue(out clip);
        public void Dispose() { while (Queue.TryDequeue(out var clip)) clip.Dispose(); }
    }
    internal sealed class RelayWatch
    {
        internal bool Owner => true;
        internal Chat.Client.ScreenSnapshot? State => null;
        internal void CheckEnd(double now, IReadOnlyList<BilibiliScreenModule.PlaylistEntry> list, bool ready,
            bool ended, double length, double position) { }
    }
}
