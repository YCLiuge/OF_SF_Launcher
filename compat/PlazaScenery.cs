using System;
using System.Collections.Generic;
using System.Globalization;
using UnityEngine;

namespace OverField.Plaza;

// This is the static Halloween layout baked into the 1.1.12 client. It includes
// a voxel pumpkin, ghosts and a checkerboard path that overlap the actual stage.
// Stage prefabs, dynamic furniture and private gardens have separate lifecycles.
internal static partial class PlazaPreset
{
    private static readonly Dictionary<int, string> Models = new(1481);
    static PlazaPreset() => AddModels();

    private static void Add(string model, string ids)
    {
        foreach (string range in ids.Split(','))
        {
            string[] ends = range.Split('-');
            int start = int.Parse(ends[0], CultureInfo.InvariantCulture);
            int end = ends.Length == 1 ? start : int.Parse(ends[1], CultureInfo.InvariantCulture);
            for (int n = start; n <= end; n++) Models.Add(n, model);
        }
    }

    internal static bool Contains(string name)
    {
        int prefix = (name?.Length ?? 0) - Batch.Length - 4;
        if (prefix <= 0 || string.CompareOrdinal(name, prefix, Batch, 0, Batch.Length) != 0) return false;
        int id = 0;
        for (int i = name.Length - 4; i < name.Length; i++)
        {
            int digit = name[i] - '0';
            if ((uint)digit > 9) return false;
            id = id * 10 + digit;
        }
        return Models.TryGetValue(id, out string model) && model.Length == prefix
            && string.CompareOrdinal(name, 0, model, 0, prefix) == 0;
    }
}

// Only the Unity thread calls this adapter. The two inputs, the server launch
// hint and the native scene snapshot, may arrive in either order.
internal sealed class PlazaScenery
{
    private const uint Plaza = 9999;
    private const string Home = "Home_Day_001_Modify";
    private const int PerFrame = 128;
    private readonly List<GameObject> hidden = new();
    private readonly Action<string> log;
    private uint min, max, scene, channel;
    private Transform root;
    private long next;
    private int cursor, attempts, childCount;
    private bool pending;

    internal PlazaScenery(Action<string> log) => this.log = log;

    internal void Configure(uint first, uint last)
    {
        if (min == first && max == last) return;
        min = first;
        max = last;
        Schedule();
    }

    internal void Snapshot(uint map, uint room)
    {
        if (scene == map && channel == room) return;
        scene = map;
        channel = room;
        Schedule();
    }

    internal void Loaded(string name)
    {
        if (name == Home) Schedule();
        else if (name == "Empty4FireAssets" || name == "Login") Snapshot(0, 0);
    }

    private void Schedule()
    {
        pending = min > 0 && scene == Plaza && channel >= min && channel <= max;
        attempts = 0;
        next = 0;
        if (!pending) Restore();
    }

    internal void Reset()
    {
        scene = channel = min = max = 0;
        pending = false;
        Restore();
    }

    private void Restore()
    {
        // A private-home transition may unload the entire original root. Unity
        // objects can outlive their native instance on the managed side.
        if (root != null)
        {
            foreach (var go in hidden)
                if (go != null && !go.activeSelf && go.transform.parent == root) go.SetActive(true);
        }
        hidden.Clear();
        root = null;
        cursor = childCount = 0;
    }

    internal void Tick()
    {
        if (!pending || Environment.TickCount64 < next) return;
        try
        {
            if (root == null)
            {
                hidden.Clear();
                // Absolute path is essential. There is a second root of the same
                // name nested inside the scene hierarchy.
                var holder = GameObject.Find("/活动家具");
                if (holder == null || holder.scene.name != Home || holder.transform.childCount == 0)
                {
                    next = Environment.TickCount64 + 250;
                    pending = ++attempts < 24;
                    return;
                }
                root = holder.transform;
                childCount = root.childCount;
                cursor = 0;
            }
            int end = Math.Min(root.childCount, Math.Min(cursor + PerFrame, childCount));
            while (cursor < end)
            {
                var child = root.GetChild(cursor++);
                if (!PlazaPreset.Contains(child.name)) continue;
                var go = child.gameObject;
                if (!go.activeSelf) continue;
                hidden.Add(go);
                go.SetActive(false);
            }
            if (cursor >= childCount || cursor >= root.childCount)
            {
                pending = false;
                log("Public plaza preset hidden: " + hidden.Count);
            }
        }
        catch (Exception error)
        {
            pending = false;
            log("Plaza preset unavailable: " + error.GetType().Name);
            Restore();
        }
    }
}
