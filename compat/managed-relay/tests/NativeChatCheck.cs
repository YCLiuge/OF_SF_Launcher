// Headless UIChatSystem fixture. The actual append, identity, history, render
// and reset methods come from the staged author source (emoji_catalog_check.py).
global using System;
global using System.Collections.Generic;
global using System.Linq;
global using Il2CppInutan;

namespace Chat.Protocol { internal sealed class Host { } }
namespace mod.st
{
    internal sealed class NetChater
    {
        public static readonly NetChater Instance = new();
        public string Nick = "";
        public NetChater Client => this;
    }
}
namespace Il2CppSystem
{
    internal static class DateTime { internal static System.DateTime Now => System.DateTime.Now; }
    namespace Collections.Generic { internal class List<T> : System.Collections.Generic.List<T> { } }
}
namespace Il2CppProtocol
{
    internal static class ChatConfigureManager
    {
        public static readonly (int ID, int Icon)[] ChatEmotion = [(11, 0)];
    }
}
namespace Il2CppInutan
{
    using Rows = Il2CppSystem.Collections.Generic.List<ChatMessageData>;

    internal enum eChatChannelType { Current, Channel, Private }
    internal static class UI_Chat_Define
    {
        public enum eMessageType { Text, Expression }
        public enum eChatType { MessageRight, MessageLeft }
    }
    internal sealed class ChatMessageData
    {
        private static int next;
        public readonly IntPtr Pointer = new(++next);
        public int EmoteID, PlayerHead, AvatarFrame, TitleID, TextHeight;
        public long PlayerID, OldTime;
        public string Message = "", PlayerNickName = "";
        public bool IsTranslateSuccess;
        public eChatChannelType ChatChannelType;
        public UI_Chat_Define.eChatType ChatPositionType;
        public UI_Chat_Define.eMessageType ChatMessageType;
        public DateTime Time;
    }
    internal sealed class PrivateData
    {
        public long PrivatePlayerID;
        public string PlayerNickName = "";
        public int PlayerHead, AvatarFrame, NewMessageCount;
        public bool IsNewPrivater;
        public Rows ChatMessageDatas = new();
    }
    internal sealed class ChatModel
    {
        public readonly Dictionary<eChatChannelType, Rows> ChatMessages = new();
        public readonly Dictionary<long, PrivateData> PrivateChatDatas = new();
    }
    internal sealed record Appearance(uint AvatarFrame);
    internal sealed record PlayerModel(long PlayerId, string NickName, int Head = 3, Appearance? Appearance = null);
    internal sealed record OtherPlayerModel(long PlayerId, string NickName, int Head = 4, int AvatarFrame = 5);
    internal sealed record PlayerEntity(PlayerModel PlayerModel);
    internal sealed class PlayerSystem
    {
        public static readonly PlayerSystem Instance = new();
        public readonly Dictionary<long, PlayerEntity> PlayerEntities = new();
        public readonly Dictionary<long, OtherPlayerModel> OtherPlayerModels = new();
    }
    internal static class IPlayerSystem
    {
        public static PlayerModel MainPlayerModel = new(1, "PC");
        public static OtherPlayerModel? GetOtherPlayerDataByID(long id) =>
            PlayerSystem.Instance.OtherPlayerModels.GetValueOrDefault(id);
    }
    internal sealed class UI_Chat_ViewSub_Item
    {
        public UI_Chat_Define.eMessageType Kind;
        public string Picture = "";
        public void SetMessageType(UI_Chat_Define.eMessageType kind) => Kind = kind;
        public void SetMessageExpression(string image) => Picture = image;
    }
    internal sealed class Transform
    {
        public readonly UI_Chat_ViewSub_Item Row = new();
        public T GetComponentInChildren<T>(bool all) => (T)(object)Row;
    }
    internal sealed class UI_Chat_ViewCtrl
    {
        public UI_Chat_ViewCtrl gameObject => this;
        public bool activeInHierarchy => true;
        public Rows _ChatDatas = new();
        public List<PrivateData> _ChatPrivates = new();
        public void Set_PrivateList_Select(int index) => Selected = _ChatPrivates[index].PrivatePlayerID;
        public long Selected = 0;
    }
    internal sealed class View
    {
        public readonly UI_Chat_ViewCtrl Ctrl = new();
        public bool Red;
        public void Set_ChatPrivate_Redpoint(bool red) => Red = red;
    }
    internal sealed class UIChatSystem
    {
        public static UIChatSystem Instance = new();
        public readonly ChatModel ChatModel = new();
        public readonly View _ViewAPI = new();
        public bool _isNewPrivateMessage;
        public long _PrivatePlayerID;
        public int _PrivatePlayerHeadID = 3;
        public string _PrivatePlayerNickName = "";
        public eChatChannelType _LastChatChannel;
        public void UpdateChatMessage(Rows rows) => _ViewAPI.Ctrl._ChatDatas = rows;
        public void GetPrivates(bool pick)
        {
            if (pick) throw new Exception("Unsolicited private chat selection");
            _ViewAPI.Ctrl._ChatPrivates = ChatModel.PrivateChatDatas.Values.ToList();
        }
    }
    internal sealed class UIMainSystem { }
    internal enum UIEventID { OnUpdateChatDataContent }
    internal sealed class ChatMessageDataUIEvent { public ChatMessageData Data = new(); }
    internal static class UIEventManager
    {
        public static readonly List<ChatMessageData> Hud = new();
        public static void SendEvent<T>(UIEventID id, ChatMessageDataUIEvent data) => Hud.Add(data.Data);
    }
}

namespace EmojiModule
{
    internal sealed partial class NativeChatIntegration
    {
        private static NativeChatIntegration? _active;
        private bool _disposed = false;
        private readonly List<EmojiEnvelope> _pending = new();
        private const string Hash = "f00";
        private readonly Func<string, string?> _sprite = hash => hash == Hash ? "verified" : null;
        private static void Guard(Action run) => run();
        private static int checks;
        private static void Check(bool value, string what)
        {
            if (!value) throw new Exception(what);
            ++checks;
        }

        public static void Main()
        {
            foreach (bool sender in new[] { true, false })
            {
                var stock = _active = new NativeChatIntegration();
                var system = UIChatSystem.Instance = new();
                var chats = system.ChatModel.ChatMessages;
                var privates = system.ChatModel.PrivateChatDatas;
                var ctrl = system._ViewAPI.Ctrl;
                var profiles = PlayerSystem.Instance.OtherPlayerModels;
                profiles.Clear();
                profiles[1] = new(1, "PC");
                profiles[2] = new(2, "Android");
                profiles[3] = new(3, "Other");
                var own = IPlayerSystem.MainPlayerModel = sender ? new(1, "PC") : new(2, "Android");
                mod.st.NetChater.Instance.Nick = own.NickName;
                UIEventManager.Hud.Clear();
                var nearby = new EmojiEnvelope("123", "PC", Hash, "cat", EmojiScope.Nearby, SenderId: 1);
                stock.Append(nearby);
                var first = chats[eChatChannelType.Current].Single();
                Check(first.PlayerID == 1 && first.PlayerNickName == "PC", "authenticated role");
                Check((first.ChatPositionType == UI_Chat_Define.eChatType.MessageRight) == sender, "sender and peer sides");
                var cell = new Transform();
                RenderMessage(ctrl, cell, 0);
                Check(cell.Row.Kind == UI_Chat_Define.eMessageType.Expression && cell.Row.Picture == "verified",
                    "native row gets the signed image on both clients");
                stock.Append(nearby with { Scope = EmojiScope.World });
                Check(chats[eChatChannelType.Channel].Count == 1 && ctrl._ChatDatas.Count == 1,
                    "message scope does not follow recipient tab");
                stock.Append(nearby with { SenderId = 9 });
                Check(chats[eChatChannelType.Current].Count == 1 && UIEventManager.Hud.Count == 2, "reject conflicting UID");
                stock.Append(nearby with { Hash = "absent" });
                Check(stock._pending.Count == 1 && chats[eChatChannelType.Current].Count == 1, "unsigned image not rendered");
                var nativeText = new ChatMessageData { Message = "ordinary chat" };
                chats[eChatChannelType.Current].Add(nativeText);
                for (int i = 0; i < 125; ++i) stock.Append(nearby);
                Check(chats[eChatChannelType.Current].Count == 101 && chats[eChatChannelType.Current].Contains(nativeText),
                    "trim 100 local stickers without evicting game rows");

                system._LastChatChannel = eChatChannelType.Private;
                system._PrivatePlayerID = 3;
                system._PrivatePlayerNickName = "Other";
                privates[3] = new PrivateData { PrivatePlayerID = 3, PlayerNickName = "Other", NewMessageCount = 8 };
                int before = UIEventManager.Hud.Count;
                long peer = sender ? 2 : 1;
                var dm = new EmojiEnvelope("123", "PC", Hash, "cat", EmojiScope.Private, sender ? 2 : 0);
                stock.Append(dm);
                Check(privates[peer].ChatMessageDatas.Count == 1 && privates[3].ChatMessageDatas.Count == 0,
                    "private echo uses captured contact after tab switch");
                Check(privates[peer].NewMessageCount == (sender ? 0 : 1) && privates[3].NewMessageCount == 8,
                    "unread isolated");
                Check(system._PrivatePlayerID == 3 && ctrl.Selected == 3, "no auto navigation");
                system._PrivatePlayerID = peer;
                system._PrivatePlayerNickName = sender ? "Android" : "PC";
                stock.Append(dm);
                Check(ctrl._ChatDatas.Count == 2 && privates[peer].NewMessageCount == 0, "selected conversation");
                Check(before == UIEventManager.Hud.Count, "private content cannot reach HUD");
                CapturePrivateHistory(peer, out var captured);
                var contact = privates[peer];
                contact.ChatMessageDatas = new() { nativeText };
                RestorePrivateHistory(peer, contact, captured);
                RestorePrivateHistory(peer, contact, captured);
                Check(contact.ChatMessageDatas.Count == 3, "native history refresh keeps two distinct sends once each");
                stock.Reset();
                Check(chats[eChatChannelType.Current].Single() == nativeText && chats[eChatChannelType.Channel].Count == 0,
                    "reconnect clears only mod history");
                Check(contact.ChatMessageDatas.Single() == nativeText && stock._pending.Count == 0, "private and retry cleanup");
            }
            Console.WriteLine($"PASS {checks} native chat model, row, contact and HUD checks using headless Unity substitutes");
        }
    }
}
