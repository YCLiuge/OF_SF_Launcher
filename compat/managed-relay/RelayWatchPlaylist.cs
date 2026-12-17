#nullable enable
using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using BilibiliScreenModule;
using UnityEngine;
using UnityEngine.UI;

namespace Ofsf.ManagedMod;

internal sealed partial class RelayWatchPanel
{
    private GameObject extras = null!, playlistButton = null!, resetLevels = null!, playlist = null!, presets = null!;
    private Text distance = null!, counter = null!, hint = null!, sourceTab = null!, libraryTab = null!;
    private readonly Text[] rows = new Text[EpisodePagination.Rows];
    private readonly GameObject[] rowTools = new GameObject[EpisodePagination.Rows];
    private readonly PlaylistEntry?[] rendered = new PlaylistEntry?[EpisodePagination.Rows];
    private readonly EpisodePagination pagination = new();
    private InputField presetName = null!;
    private PlaylistLibrary? library;
    private IReadOnlyList<PlaylistEntry> localList = Array.Empty<PlaylistEntry>();
    private bool playlistOpen, libraryOpen;
    private string prompt = "";
    private string confirmPreset = "";
    private long confirmUntil;

    private void CreatePlaylist()
    {
        extras = Box(panel!, "Options", -422, 352, 406, 36);
        distance = ButtonLabel(extras, "", -406, 0, 130, video.ToggleDistanceAudio);
        resetLevels = ButtonLabel(extras, "恢复音量亮度", -268, 0, 130, () => video.Adjust(70, 100)).transform.parent.gameObject;
        playlistButton = ButtonLabel(extras, "分集与列表", -130, 0, 130, () =>
        {
            playlistOpen = true;
            OpenList(video.Entries.Count == 0);
            scrub.Cancel();
        }).transform.parent.gameObject;

        // This page reuses the same draggable window. A solid background
        // captures pointer events before they can hit a control beneath it.
        playlist = Box(panel!, "Playlist", -438, 0, 438, 538);
        playlist.AddComponent<Image>().color = new Color(.09f, .16f, .23f, 1);
        Label(playlist, "分集与本机列表", -422, 10, 302, 36, 18).color = Accent;
        ButtonLabel(playlist, "返回", -78, 10, 62, () => { playlistOpen = false; renderAt = 0; });
        sourceTab = ButtonLabel(playlist, "合集 / 分 P", -422, 49, 119, () => OpenList(false));
        libraryTab = ButtonLabel(playlist, "本机列表", -296, 49, 109, () => OpenList(true));
        ButtonLabel(playlist, "‹", -180, 49, 38, () => pagination.Move(-1));
        counter = Label(playlist, "", -141, 49, 86, 36, 14);
        ButtonLabel(playlist, "›", -54, 49, 38, () => pagination.Move(1));
        for (int i = 0; i < rows.Length; ++i)
        {
            int slot = i, y = 92 + 40 * i;
            rows[i] = ButtonLabel(playlist, "", -422, y, 272, () => PickRow(slot));
            rows[i].fontSize = 14;
            rows[i].horizontalOverflow = HorizontalWrapMode.Wrap;
            rows[i].verticalOverflow = VerticalWrapMode.Truncate;
            var ops = rowTools[i] = Box(playlist, "Edit", -144, y, 128, 36);
            ButtonLabel(ops, "↑", -128, 0, 40, () => EditRow(slot, -1));
            ButtonLabel(ops, "↓", -84, 0, 40, () => EditRow(slot, 1));
            ButtonLabel(ops, "删", -40, 0, 40, () => EditRow(slot, 0));
        }
        presets = Box(playlist, "Presets", -422, 414, 406, 78);
        ButtonLabel(presets, "加入已填 BV", -406, 0, 129, AddEntered);
        ButtonLabel(presets, "切换预设名", -270, 0, 132, CyclePreset);
        ButtonLabel(presets, "重读本机列表", -131, 0, 131, () => OpenList(true));
        var row = Box(presets, "Name", -406, 42, 406, 36);
        presetName = Field(row, "本机预设名", "", -406, 205, PlaylistLibrary.MaxNameLength);
        ButtonLabel(row, "另存", -193, 0, 91, () => ApplyPreset(false));
        ButtonLabel(row, "载入", -95, 0, 95, () => ApplyPreset(true));
        hint = Label(playlist, "", -422, 496, 406, 36, 14);
        playlist.SetActive(false);
    }

    private IReadOnlyList<PlaylistEntry> Listed => libraryOpen ? localList : video.Entries;

    private void OpenList(bool localMode)
    {
        libraryOpen = localMode;
        prompt = confirmPreset = "";
        if (localMode)
        {
            EditLibrary(() =>
            {
                BilibiliPaths.Configure(() => MelonLoader.Utils.MelonEnvironment.GameRootDirectory,
                    () => Path.GetDirectoryName(Application.dataPath), () => AppContext.BaseDirectory);
                library ??= new PlaylistLibrary(BilibiliPaths.DataDirectory);
                library.Reload();
            }, "");
        }
        pagination.Open(WatchPlayback.Index(session?.State, Listed), Listed.Count, !localMode && video.Loading);
        renderAt = 0;
    }

    private void EditLibrary(Action edit, string success)
    {
        confirmPreset = "";
        try
        {
            edit();
            localList = library!.Entries;
            prompt = success;
        }
        catch (Exception ex)
        {
            prompt = ex is InvalidDataException or InvalidOperationException or ArgumentException
                ? ex.Message : "本机列表读写失败，已保留原文件。";
        }
        renderAt = 0;
    }

    private void AddEntered()
    {
        if (library == null || !RelayWatch.TryVideo(id.text, page.text, out var bv, out var part))
        {
            prompt = "请先返回并填写有效的 BV 号及分 P。";
            return;
        }
        var entry = video.Entries.FirstOrDefault(item => item.Bvid == bv && item.Page == part);
        EditLibrary(() => library.Add(entry ?? new(bv, part, bv + " P" + part)), "已加入。点击条目从这里开始播放。");
        pagination.Open(localList.Count - 1, localList.Count, false);
    }

    private void CyclePreset()
    {
        var names = library?.PresetNames;
        if (names == null || names.Count == 0) { prompt = "还没有预设。输入名称后点击另存。"; return; }
        int i = 0;
        while (i < names.Count && names[i] != presetName.text) ++i;
        presetName.text = names[i + 1 >= names.Count ? 0 : i + 1];
        prompt = confirmPreset = "";
    }

    private void ApplyPreset(bool load)
    {
        if (library == null) return;
        string name = presetName.text.Trim();
        if (!load && library.PresetNames.Contains(name, StringComparer.OrdinalIgnoreCase))
        {
            prompt = "已有同名预设，请换一个名称。";
            return;
        }
        if (load && localList.Count > 0 && (confirmPreset != name || Environment.TickCount64 > confirmUntil))
        {
            confirmPreset = name;
            confirmUntil = Environment.TickCount64 + 4500;
            prompt = "再次载入将替换本机列表。需要保留时请先另存。";
            return;
        }
        EditLibrary(() =>
        {
            if (load) library.LoadPreset(name);
            else library.SavePreset(name);
        }, load ? "已载入预设。" : "已另存预设。");
        pagination.Open(0, localList.Count, false);
    }

    private int RowIndex(int slot)
    {
        int i = pagination.Page * EpisodePagination.Rows + slot;
        var list = Listed;
        return i < list.Count && rendered[slot] == list[i] ? i : -1;
    }

    private void EditRow(int slot, int move)
    {
        int i = RowIndex(slot);
        if (!libraryOpen || library == null || i < 0 || i + move < 0 || i + move >= localList.Count) return;
        EditLibrary(() =>
        {
            if (move == 0) library.RemoveAt(i);
            else library.Move(i, i + move);
        }, "本机列表已保存，当前播放顺序在重新选片后更新。");
        pagination.Open(i + move, localList.Count, false);
    }

    private void PickRow(int slot)
    {
        int i = RowIndex(slot);
        if (session?.Owner != true || session.Busy || i < 0) return;
        var item = Listed[i];
        bool selected = libraryOpen ? session.SelectOrder(localList, i)
            : session.Select(item.Bvid, item.Page.ToString(CultureInfo.InvariantCulture)) != null;
        if (selected) { playlistOpen = false; renderAt = 0; }
    }

    private void RenderPlaylist()
    {
        panel!.GetComponent<RectTransform>().sizeDelta = new Vector2(438, 538);
        var list = Listed;
        pagination.Refresh(list.Count, !libraryOpen && video.Loading);
        counter.text = $"{pagination.Page + 1} / {pagination.Pages}";
        sourceTab.color = libraryOpen ? Color.white : Accent;
        libraryTab.color = libraryOpen ? Accent : Color.white;
        presets.SetActive(libraryOpen);
        for (int slot = 0; slot < rows.Length; ++slot)
        {
            int i = pagination.Page * EpisodePagination.Rows + slot;
            var label = rows[slot];
            var button = label.transform.parent.gameObject;
            button.SetActive(i < list.Count);
            rowTools[slot].SetActive(libraryOpen && i < list.Count);
            rendered[slot] = i < list.Count ? list[i] : null;
            if (rendered[slot] is not { } entry) continue;
            int width = libraryOpen ? 272 : 406;
            button.GetComponent<RectTransform>().sizeDelta = new Vector2(width, 36);
            button.GetComponent<RectTransform>().anchoredPosition = new Vector2(width - 422, -92 - 40 * slot);
            label.GetComponent<RectTransform>().sizeDelta = new Vector2(width, 36);
            label.text = $"{i + 1} · P{entry.Page}  {entry.Title}";
            label.color = session?.State?.Bvid == entry.Bvid && session.State.Page == entry.Page ? Accent : Color.white;
        }
        hint.text = !string.IsNullOrEmpty(prompt) ? prompt :
            !libraryOpen && video.Loading ? "正在解析分集…" :
            list.Count > 0 ? "点击条目切换频道片源，预设仅保存在本机。" :
            libraryOpen ? "填写 BV 后点加入，也可载入预设。" : "当前视频没有其他分集。";
    }
}
