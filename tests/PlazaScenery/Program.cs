// Run the production PC/Android filter with a tiny scene graph. No Unity or game files needed.
using System;
using System.Collections.Generic;
using System.Linq;
using OverField.Plaza;
using UnityEngine;

static void Check(bool condition, string what)
{
    if (!condition) throw new Exception(what);
}

string expected = "BuildingBlockCube_Black" + PlazaPreset.Batch + "1828";
Check(PlazaPreset.Contains(expected), "known voxel");
foreach (var other in new[] { null, "", "Player" + expected, expected + "(Clone)",
    "Stage" + PlazaPreset.Batch + "1828", expected[..^1] + "x", expected[..^4] + "0001" })
    Check(!PlazaPreset.Contains(other), "match must require an exact model and baked ID");

const string Home = "Home_Day_001_Modify";
List<string> logs = new();
var view = new PlazaScenery(logs.Add);
view.Snapshot(9999, 2);
view.Tick();
Check(GameObject.Searches == 0, "unconfigured and old servers");
view.Configure(1, 99999);
view.Tick();
var plaza = GameObject.Root = new GameObject("活动家具", Home);
var items = Enumerable.Range(0, 300).Select(_ => plaza.Add(expected)).ToList();
var personal = plaza.Add(expected + "(Clone)");
var stage = plaza.Add("Place_Stage");
var alreadyOff = plaza.Add(expected);
alreadyOff.SetActive(false);
view.Loaded(Home);
view.Tick();
Check(items.Count(a => !a.activeSelf) == 128, "bounded first frame");
view.Snapshot(9999, 1000001);
Check(items.All(a => a.activeSelf) && !alreadyOff.activeSelf, "cancel during scan, preserve existing state");
view.Snapshot(9999, 1);
for (var i = 0; i < 3; i++) view.Tick();
Check(items.All(a => !a.activeSelf) && stage.activeSelf && personal.activeSelf, "public only");
var visited = GameObject.Visits;
for (var i = 0; i < 600; i++) view.Tick();
Check(GameObject.Visits == visited, "no frame polling after load");
view.Snapshot(9999, 2);
view.Tick();
Check(items.All(a => !a.activeSelf), "public channel switch");
items[0].transform.parent = null;
view.Snapshot(9999, 1000001);
Check(!items[0].activeSelf && items.Skip(1).All(a => a.activeSelf), "do not restore detached children");
Check(!alreadyOff.activeSelf, "independently disabled object remains hidden");
var otherRoot = GameObject.Root = new GameObject("活动家具", "OtherScene");
var otherChild = otherRoot.Add(expected);
view.Snapshot(9999, 1);
view.Tick();
Check(otherChild.activeSelf, "root with same name in another scene");
GameObject.Root = plaza;
view.Loaded(Home);
view.Tick();
view.Loaded("Login");
Check(!items[0].activeSelf && items.Skip(1).All(a => a.activeSelf), "return to login");
view.Reset();
view.Snapshot(9999, 1);
view.Tick();
Check(items.Skip(1).All(a => a.activeSelf), "hint cleared on reset");
Console.WriteLine("PASS baked model IDs, stage, personal items, 128/frame, scene and channel transitions");

namespace UnityEngine
{
    internal sealed class GameObject
    {
        internal static GameObject Root;
        internal static int Searches, Visits;
        internal Transform transform;
        internal Scene scene;
        internal bool activeSelf = true;
        internal GameObject(string name, string map)
        {
            scene = new Scene(map);
            transform = new Transform { gameObject = this, name = name };
        }
        internal GameObject Add(string name)
        {
            var child = new GameObject(name, scene.name);
            child.transform.parent = transform;
            transform.children.Add(child.transform);
            return child;
        }
        internal void SetActive(bool value) => activeSelf = value;
        internal static GameObject Find(string path)
        {
            Searches++;
            return path == "/活动家具" ? Root : null;
        }
    }
    internal record Scene(string name);
    internal sealed class Transform
    {
        internal List<Transform> children = new();
        internal string name;
        internal GameObject gameObject;
        internal Transform parent;
        internal int childCount => children.Count;
        internal Transform GetChild(int index)
        {
            GameObject.Visits++;
            return children[index];
        }
    }
}
