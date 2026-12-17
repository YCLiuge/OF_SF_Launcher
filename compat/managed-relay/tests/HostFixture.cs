#nullable enable
global using System;
global using System.Collections.Generic;
global using System.Linq;
global using System.Threading;
using System.Threading.Tasks;
using UnityEngine;

[assembly: System.Runtime.CompilerServices.InternalsVisibleTo("RelayCheck")]

namespace BilibiliScreenModule
{
    internal sealed class WorldScreen : IDisposable
    {
        internal static WorldScreen? Current;
        internal string? Error, Url;
        internal bool Exists, Playing, Forced;
        internal bool Poster, FailedPoster;
        internal void ShowPoster(bool visible, bool failed = false) =>
            (Poster, FailedPoster) = (visible, visible && failed);
        internal bool Prepared => Url != null;
        internal bool Preparing => false;
        internal bool SuppressFrames;
        internal bool HasFrame => Prepared && !SuppressFrames;
        internal double Position;
        internal float X, Y, Z, Yaw, Width;
        internal void Place(float x, float y, float z, float yaw, float width)
        {
            Current = this;
            Exists = true;
            (X, Y, Z, Yaw, Width) = (x, y, z, yaw, width);
        }
        internal bool Completed { get; set; }
        internal double Duration { get; set; }
        internal bool Visible = true;
        internal void SetVisible(bool visible) => Visible = visible;
        internal void SetVolume(float volume) { }
        internal void SetNoDistanceAttenuation(bool enabled) { }
        internal void SetBrightness(float value) { }
        internal void Stop() { Url = null; Playing = false; }
        internal void ResumeAfterEnd() => Completed = false;
        internal void OpenMedia(string url, bool live = false) { Url = url; Completed = false; }
        internal void Sync(double position, bool playing, bool force) =>
            (Position, Playing, Forced) = (position, playing, force);
        public void Dispose() { Url = Error = null; Exists = false; Current = null; }
    }
}

namespace Il2CppInutan
{
    internal sealed class PlayerSystem
    {
        internal static readonly PlayerSystem Instance = new();
        internal PlayerSystem MainPlayerEntity => this;
        internal PlayerSystem PlayerModel => this;
        internal long MainPlayerID = 101;
        internal string NickName = "甲";
    }

    internal sealed class IHomeSystem
    {
        internal static IHomeSystem? sys = new();
        internal uint _channelId_k__BackingField;
    }
}

// Only the Unity runtime, scene objects, and module loader are stand-ins.
// NetChater, the proxy, the host command dispatcher and Logic all run unchanged.
namespace UnityEngine
{
    internal sealed class GameObject
    {
        internal GameObject(string name) { }
        internal GameObject transform => this;
        internal void SetParent(GameObject other) { }
    }
}

namespace mod.st
{
    internal sealed class NetPlayer
    {
        internal static readonly NetPlayer Instance = new();
        internal static GameObject? root;
        internal readonly Dictionary<string, GameObject> players = new();
        internal readonly Dictionary<string, List<GameObject>> FollowplayersList = new();
        internal void reset() { players.Clear(); FollowplayersList.Clear(); }
    }
}

namespace MelonLoader
{
    internal static class MelonLogger
    {
        internal static void Msg(string line) { }
        internal static void Error(string line) => throw new InvalidOperationException(line);
    }
}

namespace ModLoader
{
    internal sealed class LogicLoader
    {
        internal static readonly LogicLoader Instance = new();
        internal sealed class Installed : IServiceProvider
        {
            internal bool Visible;
            internal bool WithLabels;
            internal int Clicks;
            public object? GetService(Type type)
            {
                if (WithLabels && type == typeof(IReadOnlyDictionary<string, string>))
                    return new Dictionary<string, string> { ["table.ready"] = "准备" };
                return type == typeof(IReadOnlyDictionary<string, Action>)
                    ? new Dictionary<string, Action> { ["open"] = () => Visible = true, ["close"] = () => Visible = false,
                        ["table.ready"] = () => Clicks++ } : null;
            }
        }
        private readonly Dictionary<string, Installed> installed = new();
        internal bool LoadModuleFromBytes(string module, byte[] image, int priority, string path) =>
            image.Length > 2 && image[0] == 'M' && image[1] == 'Z' && installed.TryAdd(module, new Installed());
        internal Installed? GetModule(string id) => installed.GetValueOrDefault(id);
        internal bool HasModule(string id) => installed.ContainsKey(id);
        internal bool UnloadModule(string id) => installed.Remove(id);
        internal void UnloadAll() => installed.Clear();
    }
}

namespace Ofsf.ManagedMod
{
    public static partial class ManagedHost
    {
        internal static void ModuleFixture(params ReleaseItem[] items)
        {
            release = items.Length == 0 ? null : (ManagedRelease)Activator.CreateInstance(typeof(ManagedRelease),
                System.Reflection.BindingFlags.NonPublic | System.Reflection.BindingFlags.Instance, null,
                new object[] { "fixture", items, Array.Empty<ReleaseItem>() }, null)!;
        }

        internal static void MemorialFixture(ReleaseItem config, ReleaseItem asset)
        {
            release!.Memorial["Resources/memorial/placement.json"] = config;
            release.Memorial["Resources/memorial/memorial.bundle"] = asset;
        }

        internal static void Fixture(Uri endpoint, string? pin, IPlayerRoleControl broker, Func<long> generation)
        {
            Close();
            roleControl = broker;
            currentGeneration = generation;
            Environment.SetEnvironmentVariable("OFSF_MANAGED_WSS_CERT_SHA256", pin);
            player = new PlayerSession(endpoint, "logic_main", broker, generation, Message, pin);
            ConfigureRelay(endpoint, "logic_main");
        }

        internal static bool Following => follow;
        internal static bool RoleInUse => player?.RoleOccupied == true;
        internal static bool RelayBusy => relay?.Busy == true;
        internal static void ElapseRetry() => retryAt = 0;
    }
}
