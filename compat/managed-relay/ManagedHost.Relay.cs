#nullable enable
using System;
using System.IO;
using System.Threading;
using System.Threading.Tasks;
using Il2CppInutan;
using mod.st;

namespace Ofsf.ManagedMod;

public static partial class ManagedHost
{
    private static RelayLink? relay;
    private static volatile bool follow;
    private static string room = "", nickname = "";
    private static long roleId;
    private static long retryAt, syncingSince;
    private static int failures;

    // Kept separate from the Unity-free transport test harness.
    static partial void TickEmoji();
    static partial void CloseEmoji();
    static partial void ToggleEmoji();
    static partial void RemoveEmojiHooks();
    static partial void TickWatch();
    static partial void CloseWatch();
    static partial void ToggleWatch();

    private static void ConfigureRelay(Uri endpoint, string module)
    {
        // Only the explicitly published, matching ACCOUNT origin can use
        // platform certificate validation without a launcher-provided pin.
        var pin = Environment.GetEnvironmentVariable("OFSF_MANAGED_WSS_CERT_SHA256");
        if (roleControl == null || currentGeneration == null ||
            (pin == null && !RelayLink.SystemOrigin(endpoint))) return;
        relay = new RelayLink(endpoint, module, pin, roleControl, currentGeneration);
        follow = true;
        Message("同服联机已开启。Alt+7 共看，Alt+8 表情。Alt+9 输入 ofsf relay off 可停止。");
    }

    // Called by Logic's existing BusinessNetworkRuntime, which still owns the
    // single Chat.Client and the room, roster, board and emoji dispatch.
    public static Task<Stream> OpenRelayAsync(string channel, string nick, CancellationToken token)
    {
        var link = relay;
        if (link == null || !follow || channel != room || nick != nickname || player?.RoleOccupied != false)
            throw new InvalidOperationException("未连接当前区服或角色已切换。");
        return link.OpenAsync(channel, token);
    }

    private static bool RelayCommand(string action, string[] parts)
    {
        if ((action == "emoji" || action == "watch") && parts.Length == 2)
        {
            if (!follow) Message("请先使用 ofsf relay 开启同服联机。");
            else if (action == "watch") ToggleWatch();
            else ToggleEmoji();
            return true;
        }
        if (action == "relay")
        {
            if (parts.Length == 3 && parts[2].Equals("off", StringComparison.OrdinalIgnoreCase))
            {
                StopRelay();
                Message("已停止区服联机。");
            }
            else if (parts.Length != 2) Message("ofsf relay · ofsf relay off");
            else if (relay == null || player == null) Message("本次启动没有可用的同服联机授权。");
            else if (player.RoleOccupied) Message("请先使用 ofsf revoke 结束角色公聊绑定。");
            else
            {
                follow = true;
                failures = 0;
                retryAt = 0;
                Message("已启用当前区服联机，进入游戏频道后连接。使用 ofsf relay off 停止。");
            }
            return true;
        }
        if (!follow && relay?.Busy != true) return false;
        if (action == "status")
        {
            var net = NetChater.Instance;
            Message(net.ChannelReady ? "区服联机频道 " + room + "。" : "正在等待当前游戏频道或重新连接。");
            return true;
        }
        // An explicit switch to public chat or revocation takes precedence
        // over automatic retries. The original command still runs exactly once.
        if (parts.Length == 2 && action is "bind" or "revoke")
        {
            StopRelay();
            Message("已停止同服联机。使用 ofsf relay 可重新启用。");
            return false;
        }
        if (action is not ("say" or "bind" or "retry" or "revoke")) return false;
        Message("角色正在使用联机中继。请先使用 ofsf relay off，再操作角色公聊。");
        return true;
    }

    private static void StopRelay()
    {
        if (!follow && relay?.Busy != true) return;
        follow = false;
        RetireChannel();
        room = nickname = "";
        roleId = 0;
        syncingSince = retryAt = failures = 0;
    }

    private static void RetireChannel()
    {
        CloseWatch();
        CloseEmoji();
        relay?.Stop();
        NetChater.Instance.Disconnect();
    }

    private static void FollowRelay()
    {
        var net = NetChater.Instance;
        // Update the physical channel and dispatch the previous socket's close
        // before deciding to reconnect, even outside the author's home scene.
        if (!follow || relay == null) { net.Tick(); return; }
        string name;
        long uid;
        // Unity can retire the native entity between scene callbacks. Treat
        // that frame as a missing role and release the old session immediately.
        try
        {
            var system = PlayerSystem.Instance;
            uid = system?.MainPlayerID ?? 0;
            name = system?.MainPlayerEntity?.PlayerModel?.NickName ?? "";
        }
        catch (Exception) { uid = 0; name = ""; }
        long now = Environment.TickCount64;
        bool changed = roleId != uid || nickname != name;
        // Retire the previous role before any queued callbacks can observe
        // its successor. A display name alone is not a role identifier.
        if (changed) RetireChannel();
        net.Tick();
        string desired = net.DesiredChannel;
        if (room != desired || changed)
        {
            if (!changed) RetireChannel();
            room = desired;
            nickname = name;
            roleId = uid;
            syncingSince = failures = 0;
            retryAt = now + 400;
        }
        if (uid <= 0 || !RelayLink.Channel(room, out _) || string.IsNullOrWhiteSpace(name)) return;
        TickEmoji();
        TickWatch();
        if (net.ChannelReady)
        {
            syncingSince = failures = 0;
            retryAt = now + 750;
            return;
        }
        if (net.IsConnected)
        {
            if (syncingSince == 0) syncingSince = now;
            if (now - syncingSince < 20000) return;
            // A stalled initial roster must not trap an otherwise live socket.
            relay.Stop();
            net.Disconnect();
        }
        syncingSince = 0;
        if (now < retryAt || relay.Busy || net.IsConnecting || player?.RoleOccupied != false) return;
        retryAt = now + Math.Min(30000, 2000 << failures);
        failures = Math.Min(failures + 1, 4);
        // The backend requires a target key for reconnect de-duplication. In
        // managed mode no hostname is resolved here. Only the broker URL is used.
        net.Connect("current-realm.invalid", 443, name);
    }
}
