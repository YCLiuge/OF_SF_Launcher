#nullable enable
using System;
using System.Globalization;
using Chat.Client;
using BilibiliScreenModule;
using Il2CppInutan;
using mod.st;
using UnityEngine;
using UnityEngine.UI;

namespace Ofsf.ManagedMod;

public static partial class ManagedHost
{
    private static RelayWatchPanel? watch;
    private static bool watchFailed, toggleWatchRequested;

    static partial void CloseWatch()
    {
        try { watch?.Dispose(); }
        catch (Exception) { /* Native objects can be gone during shutdown. */ }
        watch = null;
        watchFailed = toggleWatchRequested = false;
    }

    static partial void ToggleWatch() => toggleWatchRequested = true;
    internal static void HideWatch() => watch?.Hide();

    static partial void TickWatch()
    {
        if (release == null) return;
        try
        {
            // An explicit command or hotkey may recreate a broken panel.
            // Don't rebuild it every frame or silently rejoin media playback.
            bool toggle = toggleWatchRequested || Input.GetKey(KeyCode.LeftAlt) && Input.GetKeyDown(KeyCode.Alpha7);
            toggleWatchRequested = false;
            if (watchFailed && !toggle) return;
            watchFailed = false;
            watch ??= new RelayWatchPanel();
            watch.Update(NetChater.Instance, toggle);
        }
        catch (Exception error)
        {
            watch?.ReleaseScreenOnFailure();
            CloseWatch();
            watchFailed = true;
            Message("共看面板暂不可用（" + error.GetType().Name + "）。按左 Alt+7 重试。");
        }
    }
}

internal sealed partial class RelayWatchPanel : RelayPanel
{
    private readonly RelayWatchVideo video = new();
    private RelayWatch? session;
    private Text channel = null!, title = null!, status = null!, playback = null!, join = null!;
    private GameObject create = null!, controls = null!, timeline = null!, retry = null!;
    private InputField id = null!, page = null!, seconds = null!, width = null!;
    private readonly TimelineInteraction scrub = new();
    private GameObject local = null!, queue = null!, seek = null!, track = null!;
    private RectTransform fill = null!;
    private Text quality = null!, sound = null!, light = null!, automatic = null!, next = null!, time = null!;
    private double displayedWidth;
    private (string, int, long) displayedVideo;
    private bool watching;
    private string placementError = "";
    private double renderAt;

    private InputField Field(GameObject parent, string placeholder, string initial, int x, int width, int limit)
    {
        var box = Box(parent, "Input", x, 0, width, 36);
        box.AddComponent<Image>().color = new Color(.05f, .1f, .14f);
        var field = box.AddComponent<InputField>();
        field.characterLimit = limit;
        field.textComponent = Label(box, "", -width + 6, 0, width - 12, 36, 15);
        field.textComponent.alignment = TextAnchor.MiddleLeft;
        var hint = Label(box, placeholder, -width + 6, 0, width - 12, 36, 14);
        hint.color = new Color(.78f, .82f, .88f);
        field.placeholder = hint;
        field.text = initial;
        return field;
    }

    private void Create()
    {
        CreateCanvas("OFSF.RelayWatch");
        panel = Box(canvas!, "Watch", -454, 16, 438, 456);
        panel.AddComponent<Image>().color = Ink;
        channel = Label(panel, "", -422, 14, 346, 36, 18);
        channel.color = Accent;
        ButtonLabel(panel, "×", -61, 14, 45, Toggle);
        title = Label(panel, "", -422, 53, 406, 40, 15);
        status = Label(panel, "", -422, 352, 406, 48, 14);
        join = ButtonLabel(panel, "加入共看", -162, 405, 146, JoinOrLeave);
        create = ButtonLabel(panel, "在身前创建屏幕", -422, 98, 186, Place).transform.parent.gameObject;
        retry = ButtonLabel(panel, "重试视频", -422, 405, 118, video.Dispose).transform.parent.gameObject;

        controls = Box(panel, "Owner", -422, 98, 406, 172);
        id = Field(controls, "BV 号、直播间号或链接", "", -406, 211, 1024);
        Label(controls, "P", -191, 0, 22, 36);
        page = Field(controls, "1", "1", -168, 53, 4);
        ButtonLabel(controls, "选片 / 直播", -106, 0, 106, SelectVideo);
        ButtonLabel(controls, "收起屏幕", -106, 46, 106, () => session?.Remove());
        timeline = Box(controls, "Timeline", -406, 46, 291, 36);
        playback = ButtonLabel(timeline, "播放", -291, 0, 78, () => session?.TogglePlayback(video.Duration));
        seek = Box(timeline, "Seek", -204, 0, 204, 36);
        seconds = Field(seek, "秒数", "", -204, 108, 12);
        ButtonLabel(seek, "定位", -87, 0, 87, () => session?.Seek(seconds.text));
        var size = Box(controls, "Size", -406, 92, 406, 36);
        ButtonLabel(size, "缩小", -406, 0, 66, () => session?.StepWidth(-1));
        width = Field(size, "宽度", "", -332, 86, 8);
        ButtonLabel(size, "放大", -238, 0, 66, () => session?.StepWidth(1));
        ButtonLabel(size, "应用", -164, 0, 76, () => session?.Resize(width.text));
        ButtonLabel(size, "复位", -80, 0, 80, () =>
        {
            width.text = RelayWatch.DefaultWidth.ToString(CultureInfo.InvariantCulture);
            session?.Resize(RelayWatch.DefaultWidth);
        });
        queue = Box(controls, "Episodes", -406, 138, 406, 36);
        ButtonLabel(queue, "−10 秒", -406, 0, 72, () => Skip(-10));
        ButtonLabel(queue, "+10 秒", -327, 0, 72, () => Skip(10));
        next = ButtonLabel(queue, "下一集", -248, 0, 112, () => session?.Advance(video.Entries));
        automatic = ButtonLabel(queue, "自动续播", -129, 0, 129, () =>
        {
            if (session?.Owner == true) session.Automatic = !session.Automatic;
        });
        track = Box(panel, "Progress", -422, 276, 406, 26);
        track.AddComponent<Image>().color = new Color(.04f, .09f, .13f);
        var bar = Box(track, "Elapsed", -406, 0, 406, 26);
        bar.AddComponent<Image>().color = new Color(.10f, .40f, .39f);
        fill = bar.GetComponent<RectTransform>();
        fill.pivot = new Vector2(0, 1);
        fill.anchoredPosition = new Vector2(-406, 0);
        time = Label(track, "", -406, 0, 406, 26, 14);

        local = Box(panel, "Local", -422, 310, 406, 36);
        ButtonLabel(local, "−", -406, 0, 30, () => video.Adjust(video.Volume - 10, video.Brightness));
        sound = Label(local, "", -375, 0, 83, 36, 14);
        ButtonLabel(local, "+", -291, 0, 30, () => video.Adjust(video.Volume + 10, video.Brightness));
        ButtonLabel(local, "−", -250, 0, 30, () => video.Adjust(video.Volume, video.Brightness - 25));
        light = Label(local, "", -219, 0, 85, 36, 14);
        ButtonLabel(local, "+", -133, 0, 30, () => video.Adjust(video.Volume, video.Brightness + 25));
        quality = ButtonLabel(local, "", -92, 0, 92, () => { scrub.Cancel(); video.CycleQuality(); });
        CreatePlaylist();
        panel.SetActive(false);
    }

    internal void Toggle()
    {
        if (panel == null) return;
        if (!panel.activeSelf) { ManagedHost.HideEmoji(); ManagedHost.HideModulePanel(); }
        renderAt = 0;
        if (panel.activeSelf) Hide();
        else { panel.SetActive(true); LayoutPanel(); }
    }

    private void JoinOrLeave()
    {
        // The owner explicitly removes the shared screen first. Leaving a
        // viewer's local playback must never disconnect the shared relay.
        if (session?.Owner == true || session?.Busy == true) return;
        watching = !watching;
        if (!watching) Detach();
        renderAt = 0;
    }

    private void SelectVideo()
    {
        if (session?.PickLive(id.text) == true) return;
        if (session?.Select(id.text, page.text) is not { } selected) return;
        id.text = selected.Bvid;
        page.text = selected.Page.ToString(CultureInfo.InvariantCulture);
    }

    private static double Clock => Environment.TickCount64 / 1000d;

    private void Skip(double delta)
    {
        if (session != null)
            session.SeekTo(TimelineInteraction.Milliseconds(session.Position(Clock) + delta, video.Duration));
    }

    private void Scrub()
    {
        var s = session;
        if (playlistOpen || panel?.activeSelf != true || s?.State is not { IsPlaying: _, LiveRoomId: 0 } state ||
            !s.Owner || s.Busy || video.Duration <= 0 || !track.activeSelf)
        {
            scrub.Cancel();
            return;
        }
        bool down = Input.GetMouseButtonDown(0);
        if (!down && !scrub.Active) return;
        var cursor = Input.mousePosition;
        var origin = track.transform.position;
        float scale = canvas!.GetComponent<Canvas>().scaleFactor;
        double x = 1 + (cursor.x - origin.x) / (406d * scale);
        if (down && x is >= 0 and <= 1 && cursor.y <= origin.y && cursor.y >= origin.y - 26 * scale)
            scrub.Begin(true, video.Duration, state.Version, x);
        if (!scrub.Validate(true, video.Duration, state.Version)) return;
        scrub.Update(x);
        if (Input.GetMouseButtonUp(0))
        {
            if (scrub.Release(true, video.Duration, state.Version, out long ms)) s.SeekTo(ms);
        }
        else if (!Input.GetMouseButton(0)) scrub.Cancel();
        renderAt = 0;
    }

    private static void Move(GameObject row, float y)
    {
        var rect = row.GetComponent<RectTransform>();
        var p = rect.anchoredPosition;
        if (p.y != -y) rect.anchoredPosition = new Vector2(p.x, -y);
    }

    private void Place()
    {
        try
        {
            var unit = PlayerSystem.Instance?.MainCharacterEntity?.Unit;
            if (unit != null && unit.gameObject.activeInHierarchy)
            {
                var player = unit.transform;
                var forward = player.forward;
                forward.y = 0;
                if (forward.sqrMagnitude < .01f) forward = Vector3.forward;
                forward.Normalize();
                var point = player.position + forward * 4 + Vector3.up * 2;
                session?.Create(new ScreenPlacement(point.x, point.y, point.z,
                    Quaternion.LookRotation(forward).eulerAngles.y, RelayWatch.DefaultWidth));
                placementError = "";
                return;
            }
        }
        catch (Exception) { /* The current character can disappear on a scene transition. */ }
        placementError = "进入游戏频道后再创建屏幕。";
    }

    internal void Update(NetChater net, bool toggle)
    {
        if (canvas == null) Create();
        if (toggle) Toggle();
        if (Visible) LayoutPanel();
        var current = watching && net.ChannelReady ? net.Client : null;
        if (current != session?.Client)
        {
            Detach();
            if (current != null) session = new RelayWatch(current, net.DesiredChannel);
        }
        double now = Clock;
        if (session != null)
        {
            session.Tick(now);
            video.Tick(session.State, session.Position(now), now);
        }
        Scrub();
        if (session != null && !scrub.Active) video.CheckEnd(session, now);
        if (!panel!.activeSelf || now < renderAt) return;
        renderAt = now + .15;
        var state = session?.State;
        bool owner = session?.Owner == true, busy = session?.Busy == true;
        if (!owner) playlistOpen = false;
        playlist.SetActive(playlistOpen);
        if (playlistOpen)
        {
            RenderPlaylist();
            LayoutPanel();
            return;
        }
        channel.text = "B 站共看  ·  频道 " + net.DesiredChannel;
        if (state?.Exists == true)
        {
            double currentWidth = state.Placement!.Width;
            string meters = currentWidth.ToString("0.######", CultureInfo.InvariantCulture);
            channel.text += "  ·  宽 " + meters + " 米";
            if (!width.isFocused && displayedWidth != currentWidth)
            {
                width.text = meters;
                displayedWidth = currentWidth;
            }
        }
        else displayedWidth = 0;
        bool live = state?.LiveRoomId > 0;
        bool vod = state?.Bvid.Length > 0;
        bool hasMedia = live || vod;
        bool showTrack = vod && video.Duration > 0;
        string phase = state?.IsPlaying == true ? "播放中" : "已暂停";
        int index = WatchPlayback.Index(state, video.Entries);
        string episode = video.Entries.Count > 1 && index >= 0 ? $"  ·  {index + 1}/{video.Entries.Count}" : "";
        string selection = live ? $"直播间 {state!.LiveRoomId}  ·  {phase}" :
            vod ? $"{state!.Bvid} P{state.Page}{episode}  ·  {phase}" : "未选择视频";
        title.text = !net.ChannelReady ? "等待区服连接…" :
            !watching ? "与同频道的 PC 和安卓玩家一起看片" :
            state == null ? "正在同步频道屏幕…" :
            !state.Exists ? "当前频道还没有屏幕" :
            (owner ? "我是房主" : "房主 " + state.OwnerName) + "  ·  " + selection;
        if (owner && hasMedia && displayedVideo != (state!.Bvid, state.Page, state.LiveRoomId) && !id.isFocused && !page.isFocused)
        {
            displayedVideo = (state.Bvid, state.Page, state.LiveRoomId);
            id.text = live ? state.LiveRoomId.ToString(CultureInfo.InvariantCulture) : state.Bvid;
            page.text = state.Page.ToString(CultureInfo.InvariantCulture);
        }
        if (!hasMedia) displayedVideo = default;
        status.text = !watching ? "本机直接从 B 站获取点播或直播。\n同频道可见房主昵称、屏幕位置、片号和进度。" :
            busy ? "正在提交…" : session?.Notice is { Length: > 0 } notice ? notice :
            state?.Exists == false ? placementError : video.Status;
        join.transform.parent.gameObject.SetActive(!owner && !busy && (watching || net.ChannelReady));
        join.text = watching ? "退出共看" : "加入共看";
        create.SetActive(state?.Exists == false && !busy);
        retry.SetActive(video.Failed);
        controls.SetActive(owner);
        timeline.SetActive(owner && hasMedia);
        seek.SetActive(vod);
        queue.SetActive(owner && vod);
        next.transform.parent.gameObject.SetActive(WatchPlayback.Next(state, session?.Entries(video.Entries)) != null);
        automatic.text = session?.Automatic == true ? "自动续播  开" : "自动续播  关";
        local.SetActive(hasMedia);
        quality.transform.parent.gameObject.SetActive(vod);
        quality.text = BilibiliSource.QualityLabel(video.Quality);
        sound.text = $"音量 {video.Volume}%";
        light.text = $"亮度 {video.Brightness}%";
        playback.text = state?.IsPlaying == true ? "暂停" :
            showTrack && state!.PositionMs >= TimelineInteraction.Milliseconds(video.Duration) ? "重播" : "播放";
        track.SetActive(showTrack);
        if (showTrack)
        {
            double elapsed = scrub.Active ? scrub.PreviewSeconds :
                TimelineInteraction.ClampSeconds(session!.Position(now), video.Duration);
            fill.sizeDelta = new Vector2((float)(406 * elapsed / video.Duration), 26);
            time.text = WatchPlayback.Time(elapsed) + "  /  " + WatchPlayback.Time(video.Duration);
        }
        int row = owner ? (vod ? 276 : 230) : state?.Exists == false ? 144 : 98;
        if (showTrack) { Move(track, row); row += 34; }
        if (hasMedia) { Move(local, row); row += 42; }
        extras.SetActive(owner || hasMedia);
        if (owner || hasMedia)
        {
            Move(extras, row);
            playlistButton.SetActive(owner);
            distance.transform.parent.gameObject.SetActive(hasMedia);
            resetLevels.SetActive(hasMedia);
            distance.text = video.DistanceAudio ? "距离衰减  开" : "距离衰减  关";
            row += 42;
        }
        bool info = status.text.Length > 0;
        if (info) { Move(status.gameObject, row); row += 50; }
        Move(join.transform.parent.gameObject, row);
        Move(retry, row);
        panel.GetComponent<RectTransform>().sizeDelta = new Vector2(438, row + (!owner || video.Failed ? 50 : 14));
        LayoutPanel();
    }

    private void Detach()
    {
        session?.Dispose();
        session = null;
        playlistOpen = false;
        video.Dispose();
        placementError = "";
        scrub.Cancel();
    }

    internal void ReleaseScreenOnFailure()
    {
        if (session != null) _ = session.ReleaseAfterPanelFailureAsync();
    }

    public override void Dispose()
    {
        try { Detach(); }
        finally { base.Dispose(); }
    }
}
