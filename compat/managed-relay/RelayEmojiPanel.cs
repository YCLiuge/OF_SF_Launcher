#nullable enable
using System;
using System.Collections.Generic;
using System.Linq;
using System.Threading.Tasks;
using Chat.Protocol;
using mod.st;
using UnityEngine;
using UnityEngine.UI;

namespace Ofsf.ManagedMod;

public static partial class ManagedHost
{
    private static RelayEmojiPanel? emoji;
    private static bool panelFailed, emojiRequested;

    static partial void CloseEmoji()
    {
        try { emoji?.Dispose(); }
        catch (Exception) { /* Unity can release scene objects before shutdown. */ }
        emoji = null;
        panelFailed = emojiRequested = false;
    }

    static partial void ToggleEmoji() => emojiRequested = true;

    internal static void HideEmoji() => emoji?.Hide();

    static partial void TickEmoji()
    {
        if (release == null) return;
        try
        {
            bool toggle = emojiRequested || Input.GetKey(KeyCode.LeftAlt) && Input.GetKeyDown(KeyCode.Alpha8);
            emojiRequested = false;
            if (panelFailed && !toggle) return;
            panelFailed = false;
            emoji ??= new RelayEmojiPanel();
            emoji.Update(release.Emoji, NetChater.Instance, toggle);
            if (release.Emoji.Length > 0) InstallEmojiHooks();
        }
        catch (Exception e)
        {
            // A missing Unity UI dependency should never stop relay recovery
            // or the original Alt+9 console.
            CloseEmoji();
            panelFailed = true;
            Message("表情面板暂不可用（" + e.GetType().Name + "）。");
        }
    }
}

internal sealed partial class RelayEmojiPanel : RelayPanel
{
    private readonly RelayEmojiImages images = new();
    private readonly List<EmojiPost> history = new();
    private readonly RawImage[] recent = new RawImage[4], choices = new RawImage[4];
    private readonly Text[] authors = new Text[4], tabs = new Text[3];
    private readonly bool[] unread = new bool[3];
    private readonly string[] labels = { "附近", "世界", "私聊" };
    private Text status = null!;
    internal bool Unread => unread[0] || unread[1] || unread[2];
    private InputField recipient = null!;
    private EmojiTab tab;
    private int page;
    private RelayEmoji? session;
    private Task<string>? sending;
    private EmojiPost? pending;
    private string feedback = "";
    private string peer = "";
    private bool dirty = true;

    private void Create(ReleaseItem[] catalog)
    {
        CreateCanvas("OFSF.RelayEmoji");
        panel = Box(canvas!, "Channel", -394, 16, 378, 342);
        panel.AddComponent<Image>().color = Ink;
        for (int i = 0; i < tabs.Length; i++)
        {
            int index = i;
            tabs[i] = ButtonLabel(panel, labels[i], -362 + i * 99, 14, 92, () =>
            {
                tab = (EmojiTab)index;
                feedback = "";
                dirty = true;
            });
        }
        ButtonLabel(panel, "×", -61, 14, 45, Toggle);
        status = Label(panel, "", -362, 53, 346, 30, 14);
        status.color = Accent;
        var input = Box(panel, "Recipient", -362, 88, 346, 34);
        input.AddComponent<Image>().color = ButtonColor;
        recipient = input.AddComponent<InputField>();
        recipient.characterLimit = 32;
        recipient.textComponent = Label(input, "", -338, 0, 330, 34);
        recipient.textComponent.alignment = TextAnchor.MiddleLeft;
        var hint = Label(input, "输入对方角色名，或点击下方来信回复", -342, 0, 338, 34, 14);
        hint.color = new Color(.78f, .82f, .88f);
        recipient.placeholder = hint;
        Label(panel, "最近收到和发送的表情", -362, 126, 346, 24, 13);

        foreach (var item in catalog)
        {
            var bytes = item.VerifyAndRead();
            if (EmojiValidation.TryValidate(bytes, out _) && images.Add(item.Sha256, bytes))
                stickerItems.Add(new() { Hash = item.Sha256, Name = System.IO.Path.GetFileNameWithoutExtension(item.Path) });
        }
        for (int i = 0; i < 4; i++)
        {
            int index = i;
            int left = -362 + i * 88;
            var row = Box(panel, "Post", left, 152, 82, 82);
            Bind(row, () =>
            {
                if (tab == EmojiTab.Private) recipient.text = authors[index].text;
            });
            recent[i] = Box(row, "Sticker", -67, 4, 52, 52).AddComponent<RawImage>();
            recent[i].raycastTarget = false;
            authors[i] = Label(row, "", -82, 57, 82, 22, 13);
            authors[i].horizontalOverflow = HorizontalWrapMode.Wrap;
            authors[i].verticalOverflow = VerticalWrapMode.Truncate;
            var pick = Box(panel, "Send", -322 + i * 69, 255, 60, 60);
            Bind(pick, () => Send(page * 4 + index, tab, tab == EmojiTab.Private ? recipient.text.Trim() : ""));
            choices[i] = Box(pick, "Sticker", -56, 4, 52, 52).AddComponent<RawImage>();
            choices[i].raycastTarget = false;
        }
        if (images.Count > 4)
        {
            int pages = (images.Count + 3) / 4;
            ButtonLabel(panel, "‹", -364, 267, 32, () => { page = (page + pages - 1) % pages; dirty = true; });
            ButtonLabel(panel, "›", -49, 267, 32, () => { page = (page + 1) % pages; dirty = true; });
        }
        panel.SetActive(false);
    }

    internal void Toggle()
    {
        if (panel == null) return;
        if (!panel.activeSelf) { ManagedHost.HideWatch(); ManagedHost.HideModulePanel(); }
        if (panel.activeSelf) Hide();
        else { panel.SetActive(true); LayoutPanel(14); }
        dirty = true;
    }

    private Texture2D? ImageAt(int index) => (uint)index < (uint)stickerItems.Count
        ? images.TextureFor(stickerItems[index].Hash) : null;

    private void Send(int index, EmojiTab scope, string target, long peerId = 0)
    {
        if (!Current || sending != null || ImageAt(index) == null) return;
        var key = stickerItems[index].Hash;
        pending = new(scope, session!.Client.Nick ?? "", key, target, PeerId: peerId);
        sending = session.Send(scope, key, target);
        feedback = "发送中…";
    }

    private void Record(EmojiPost post)
    {
        if (history.Count >= 64) history.RemoveAt(0);
        history.Add(post);
        if (post.From != session?.Client.Nick) unread[(int)post.Tab] = true;
        AppendStock(post);
        PresentBubble(post);
        dirty = true;
    }

    internal void Update(ReleaseItem[] catalog, NetChater net, bool toggle)
    {
        if (canvas == null) Create(catalog);
        if (toggle) Toggle();
        if (Visible) LayoutPanel(14);
        var current = net.Client;
        if (current != session?.Client)
        {
            ResetStock();
            session?.Dispose();
            session = current == null ? null : new RelayEmoji(current, net.DesiredChannel, images.Keys);
            sending = null;
            pending = null;
            shown = null;
            recipient.text = "";
            feedbackUntil = 0;
            ResetBubbles();
            history.Clear();
            Array.Clear(unread);
            feedback = "";
            dirty = true;
        }
        if (session != null && images.Count != 0) StartStock();
        while (session?.Next() is { } post) Record(post);
        if (sending?.IsCompleted == true)
        {
            feedback = sending.GetAwaiter().GetResult();
            sending = null;
            if (feedback == "")
            {
                if (pending != null && (pending.Tab == EmojiTab.Private || session?.TextOnly == true)) Record(pending);
                feedback = "已发送";
            }
            pending = null;
            feedbackUntil = Environment.TickCount64 + 2200;
        }
        TickNative();
        string to = tab == EmojiTab.Private ? recipient.text.Trim() : "";
        if (peer != to) { peer = to; dirty = true; }
        string line = !net.ChannelReady ? "等待区服联机…" : images.Count == 0 ? "区服未提供可用表情" :
            feedback != "" ? feedback : tab == EmojiTab.Private ? "私聊仅发送给指定角色" :
            "频道 " + net.DesiredChannel + " · 仅同频道可见，点击下方图片发送";
        if (status.text != line) status.text = line;
        if (!dirty) return;
        dirty = false;
        if (panel!.activeSelf) unread[(int)tab] = false;
        for (int i = 0; i < tabs.Length; i++)
        {
            tabs[i].text = labels[i] + (unread[i] ? "  •" : "");
            tabs[i].color = i == (int)tab ? Accent : Color.white;
        }
        recipient.gameObject.SetActive(tab == EmojiTab.Private);
        var posts = history.Where(p => p.InTab(tab, current?.Nick ?? "", peer)).TakeLast(4).ToArray();
        for (int i = 0; i < 4; i++)
        {
            recent[i].transform.parent.gameObject.SetActive(i < posts.Length);
            if (i < posts.Length)
            {
                var message = posts[i];
                recent[i].texture = images.TextureFor(message.Hash);
                authors[i].text = tab == EmojiTab.Private && message.From == current?.Nick
                    ? message.To : message.From;
            }
            var texture = ImageAt(page * 4 + i);
            choices[i].transform.parent.gameObject.SetActive(texture != null);
            choices[i].texture = texture;
        }
    }

    public override void Dispose()
    {
        session?.Dispose();
        DetachNative();
        ResetBubbles();
        DisableStock();
        base.Dispose();
        images.Dispose();
    }
}
