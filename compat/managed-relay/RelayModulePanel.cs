#nullable enable
using System;
using System.Collections.Generic;
using ModLoader;
using UnityEngine;
using UnityEngine.UI;

namespace Ofsf.ManagedMod;

public static partial class ManagedHost
{
    private static RelayModulePanel? modulePanel;
    private static bool modulePanelFailed;

    static partial void CloseModulePanel()
    {
        try { modulePanel?.Dispose(); }
        catch (Exception) { /* The scene may already have been destroyed. */ }
        modulePanel = null;
        modulePanelFailed = false;
    }

    internal static void HideModulePanel() => modulePanel?.Hide();

    static partial void CloseMenuOnLaunch() => HideModulePanel();

    static partial void OpenPanel(string key, ref bool opened)
    {
        if (key == "watch")
        {
            if (watch?.Visible != true) ToggleWatch();
        }
        else if (emoji?.Visible != true) ToggleEmoji();
        opened = true;
    }

    static partial void TickModulePanel()
    {
        if (release == null) return;
        try
        {
            bool alt = Input.GetKey(KeyCode.LeftAlt);
            bool toggle = alt && Input.GetKeyDown(KeyCode.Alpha6);
            bool hide = alt && Input.GetKeyDown(KeyCode.Alpha5);
            if (modulePanelFailed && !toggle && !hide) return;
            modulePanelFailed = false;
            modulePanel ??= new RelayModulePanel();
            modulePanel.Update(toggle, hide);
        }
        catch (Exception error)
        {
            CloseModulePanel();
            modulePanelFailed = true;
            Message("功能面板暂不可用（" + error.GetType().Name + "）。左 Alt+6 重试，或输入 ofsf modules。");
        }
    }

    internal sealed class RelayModulePanel : RelayPanel
    {
        // Each row calls the original Logic module, preserving the same
        // state and shutdown paths used by the author's console commands.
        private static readonly MenuEntry[] Tools =
        {
            new("显示坐标", "logic_main", "coordinates-on", "coordinates-off", "关闭"),
            new("指令面板", "logic_main", "command-panel-on", "command-panel-off", "关闭"),
            new("相机轨道", "logic_main", "orbit-start", "orbit-stop", "停止"),
            new("播放轨道", "logic_main", "orbit-play", "orbit-pause", "暂停"),
            new("准备镜头", "logic_main", "shot-prepare", "shot-stop", "停止"),
            new("播放镜头", "logic_main", "shot-play", "shot-pause", "暂停"),
            new("自由相机", "logic_main", "custom-camera-on", "custom-camera-off", "关闭"),
            new("编辑相机控制", "logic_main", "camera-control-on", "camera-control-off", "关闭"),
            new("显示轨道", "logic_main", "orbit-tracks-on", "orbit-tracks-off", "隐藏"),
            new("镜头看向角色", "logic_main", "camera-look-on", "camera-look-off", "关闭"),
            new("镜头净屏", "logic_main", "shot-clean-on", "shot-clean-off", "关闭"),
            new("无人机", "logic_main", "drone-on", "drone-off", "关闭"),
            new("传送门", "logic_main", "portal-start", "portal-stop", "停止"),
            new("钓鱼", "logic_main", "fishing-start", "fishing-stop", "停止"),
            new("关闭图片", "logic_main", "image-close")
        };

        private const string DockKey = Preference + "Dock";
        private const int Rows = 7;
        private GameObject grip = null!;
        private Text gripLabel = null!, heading = null!, hint = null!, pages = null!, visibility = null!, emojiTab = null!;
        private readonly RelayDrag gripDrag = new();
        private readonly Text[] primary = new Text[Rows], secondary = new Text[Rows], tabs = new Text[3];
        private GameObject previous = null!, next = null!;
        private IReadOnlyList<MenuEntry> actions = Array.Empty<MenuEntry>();
        private int tab, page;
        private long refreshAt;
        private bool hidden;
        private long noticeUntil;
        private string notice = "";
        private bool mapOptions;
        private static readonly string[] MapRows = { "载入本机地图", "回滚地图", "查看状态  ·  Alt+9", "停用地图模块", "返回玩法" };

        private void Create()
        {
            CreateCanvas("OFSF.Modules");
            Dock = ReadPosition(DockKey) ?? RelayLayout.Home;
            try { hidden = PlayerPrefs.GetInt(DockKey + ".hidden", 0) != 0; }
            catch (Exception) { hidden = false; }
            grip = Box(canvas!, "Move or open Mod", -56, 8, (int)RelayLayout.GripWidth, (int)RelayLayout.GripHeight);
            grip.AddComponent<Image>().color = new Color(.09f, .16f, .23f, .82f);
            gripLabel = Label(grip, "Mod", -48, 0, 48, 32, 14);
            panel = Box(canvas!, "Modules", -376, 16, 360, 514);
            panel.AddComponent<Image>().color = Ink;
            heading = Label(panel, "", -344, 8, 262, 36, 18);
            heading.color = Accent;
            ButtonLabel(panel, "×", -61, 8, 45, Hide);
            ButtonLabel(panel, "共看  Alt+7", -344, 50, 158, () => OpenRelay("watch"));
            emojiTab = ButtonLabel(panel, "表情  Alt+8", -174, 50, 158, () => OpenRelay("emoji"));
            string[] names = { "玩法", "工具", "扩展" };
            for (int i = 0; i < tabs.Length; i++)
            {
                int index = i;
                tabs[i] = ButtonLabel(panel, names[i], -344 + i * 112, 94, 104, () =>
                {
                    tab = index;
                    mapOptions = false;
                    notice = "";
                    page = 0;
                    Refresh();
                });
            }
            for (int i = 0; i < Rows; i++)
            {
                int index = i;
                primary[i] = ButtonLabel(panel, "", -344, 139 + i * 41, 227, () => Run(index, false));
                primary[i].resizeTextForBestFit = true;
                primary[i].resizeTextMinSize = 12;
                primary[i].resizeTextMaxSize = 16;
                secondary[i] = ButtonLabel(panel, "", -107, 139 + i * 41, 91, () => Run(index, true));
            }
            previous = ButtonLabel(panel, "‹", -344, 432, 40, () => { page--; Refresh(); }).transform.parent.gameObject;
            next = ButtonLabel(panel, "›", -228, 432, 40, () => { page++; Refresh(); }).transform.parent.gameObject;
            pages = Label(panel, "", -304, 432, 76, 36, 14);
            visibility = ButtonLabel(panel, "", -176, 432, 160, ToggleGrip);
            hint = Label(panel, "", -344, 472, 328, 36, 13);
            Hide();
        }

        private void OpenRelay(string action)
        {
            if (!follow || !RelayLink.Channel(room, out _))
            {
                Notify("请先进入游戏频道，或在 Alt+9 输入 ofsf relay。");
                return;
            }
            RelayCommand(action, new[] { "ofsf", action });
        }

        private void ToggleGrip()
        {
            hidden = !hidden;
            gripDrag.End();
            try { PlayerPrefs.SetInt(DockKey + ".hidden", hidden ? 1 : 0); }
            catch (Exception) { /* Keep the running session functional. */ }
            Refresh();
        }

        private void Toggle()
        {
            if (Visible) { Hide(); return; }
            HideEmoji();
            HideWatch();
            Refresh();
            panel!.SetActive(true);
            LayoutPanel();
        }

        private void Notify(string message)
        {
            notice = message;
            noticeUntil = Environment.TickCount64 + 5000;
            hint.text = message;
        }

        private void RunMap(int index)
        {
            if (index == 4) { mapOptions = false; page = 1; notice = ""; return; }
            bool stop = index == 3;
            if (index == 0)
            {
                string? root = System.IO.Path.GetDirectoryName(Application.dataPath);
                if (string.IsNullOrEmpty(root) ||
                    !System.IO.File.Exists(System.IO.Path.Combine(root, "UserData", "MapHotUpdate", "manifest.json")))
                {
                    Notify("未找到 UserData/MapHotUpdate/manifest.json。");
                    return;
                }
            }
            string op = index switch { 0 => "map-load", 1 => "map-rollback", _ => "map-status" };
            bool ok = SelectModule("map", stop, op);
            Notify(!ok ? "操作未完成，请在 Alt+9 检查地图文件及场景。" :
                stop ? "已停用地图模块。" : "已提交，按 Alt+9 查看地图状态。");
        }

        private void Run(int slot, bool alternate)
        {
            int index = page * Rows + slot;
            if (mapOptions) RunMap(index);
            else if (tab == 0)
            {
                if (index >= Features.Length) return;
                var key = Features[index].Key;
                if (!alternate && key == "map")
                {
                    mapOptions = true;
                    page = 0;
                    notice = "";
                }
                else if (!alternate && key == "memorial" &&
                    release?.Memorial.ContainsKey("Resources/memorial/placement.json") != true)
                    Notify("本次发布未附纪念物模型或摆放配置。");
                else if (!SelectModule(key, alternate))
                    Notify("操作未完成，请按 Alt+9 查看原因。");
                else if (alternate) Notify("已停用" + Features[index].Name + "。");
                else if (key is "modules" or "guard") Notify("已启用。按 Alt+9 查看控制台信息。");
            }
            else if ((uint)index < actions.Count)
            {
                var action = actions[index];
                if (!RunMenu(action, alternate)) Notify("操作未完成，请按 Alt+9 查看原因。");
                else if (tab == 1 && !alternate) Hide();
                else if (action.Pack != null && (alternate || action.Command.Length == 0))
                    Notify(ChoicesAvailable ? (alternate ? "已停用 " : "已启用 ") + action.Module + "。" :
                        (alternate ? "本次已停用，保存失败，下次可能仍会启用。" : "本次已启用，未能保存选择。"));
            }
            Refresh();
        }

        private void Refresh()
        {
            refreshAt = Environment.TickCount64 + 500;
            var net = mod.st.NetChater.Instance;
            heading.text = net.ChannelReady ? "Mod 功能  ·  频道 " + net.DesiredChannel : "Mod 功能  ·  未连接频道";
            visibility.text = hidden ? "显示入口  Alt+5" : "隐藏入口  Alt+5";
            emojiTab.text = emoji?.Unread == true ? "新表情  Alt+8" : "表情  Alt+8";
            for (int i = 0; i < tabs.Length; i++) tabs[i].color = i == tab ? Accent : Color.white;
            hint.text = tab == 0 ? "拖动 Mod 或标题栏可移位。停用将卸载对应模块。" :
                tab == 1 ? "沿用作者工具。按 Alt+9 可查看控制台输出。" : "记住本区服的选择。包内容变更后需重新确认。";
            if (tab == 1) actions = Tools;
            else if (tab == 2)
            {
                try { actions = SdkMenu(); }
                catch (Exception) { actions = Array.Empty<MenuEntry>(); }
                if (actions.Count == 0) hint.text = "当前发布代没有可用的 SDK 扩展。";
                else if (!ChoicesAvailable) hint.text = "无法保存选择。下次启动请核对扩展状态。";
                else if (!net.ChannelReady) hint.text = "可先启用扩展。进入游戏频道后显示动作。";
            }
            if (mapOptions) hint.text = "仅载入本机 UserData/MapHotUpdate 中配置的地图。";
            if (notice.Length > 0 && Environment.TickCount64 < noticeUntil) hint.text = notice;
            int count = mapOptions ? MapRows.Length : tab == 0 ? Features.Length : actions.Count;
            int total = Math.Max(1, (count + Rows - 1) / Rows);
            page = Math.Clamp(page, 0, total - 1);
            previous.SetActive(total > 1);
            next.SetActive(total > 1);
            pages.text = total > 1 ? (page + 1) + " / " + total : "Alt+6";
            for (int i = 0; i < Rows; i++)
            {
                int index = page * Rows + i;
                var start = primary[i].transform.parent.gameObject;
                var stop = secondary[i].transform.parent.gameObject;
                start.SetActive(index < count);
                if (index >= count) { stop.SetActive(false); continue; }
                bool pair;
                if (mapOptions)
                {
                    primary[i].text = MapRows[index];
                    pair = false;
                }
                else if (tab == 0)
                {
                    var feature = Features[index];
                    primary[i].text = feature.Name;
                    secondary[i].text = "停用";
                    pair = LogicLoader.Instance.HasModule(OptionalModules[feature.Key]);
                }
                else
                {
                    var row = actions[index];
                    primary[i].text = row.Label;
                    secondary[i].text = row.SecondaryLabel;
                    pair = row.Secondary.Length > 0;
                }
                stop.SetActive(pair);
                float width = pair ? 227 : 328;
                var button = start.GetComponent<RectTransform>();
                button.anchoredPosition = new Vector2(-344 + width, -139 - i * 41);
                button.sizeDelta = primary[i].rectTransform.sizeDelta = new Vector2(width, 36);
            }
        }

        private void UpdateGrip()
        {
            bool show = !hidden && !Visible && emoji?.Visible != true && watch?.Visible != true &&
                !MsgUI.i.ManagedConsoleVisible;
            if (grip.activeSelf != show) grip.SetActive(show);
            if (!show || !Application.isFocused) { gripDrag.End(); return; }
            bool unread = emoji?.Unread == true;
            string text = unread ? "Mod •" : "Mod";
            if (gripLabel.text != text)
            {
                gripLabel.text = text;
                gripLabel.color = unread ? Accent : Color.white;
            }
            var layout = Layout();
            const float w = RelayLayout.GripWidth, h = RelayLayout.GripHeight;
            var at = layout.At(Dock, w, h);
            var mouse = Mouse(layout);
            if (Input.GetMouseButtonDown(0)) gripDrag.Start(mouse, at, w, h);
            if (gripDrag.Pressed)
            {
                var moved = gripDrag.Move(mouse);
                if (gripDrag.Moved)
                {
                    Dock = layout.Position(moved, w, h);
                    at = layout.At(Dock, w, h);
                }
                if (Input.GetMouseButtonUp(0))
                {
                    if (gripDrag.End()) { grip.SetActive(false); Toggle(); }
                    else StorePosition(DockKey, Dock);
                }
                else if (!Input.GetMouseButton(0)) gripDrag.End();
            }
            PlaceRect(grip.GetComponent<RectTransform>(), layout, at, w);
        }

        internal void Update(bool toggle, bool hide)
        {
            if (canvas == null) Create();
            if (hide) ToggleGrip();
            if (toggle) Toggle();
            if (Visible)
            {
                LayoutPanel();
                if (Environment.TickCount64 >= refreshAt) Refresh();
            }
            UpdateGrip();
        }
    }
}
