#nullable enable
using System;
using System.Globalization;
using System.IO;
using System.Net;
using System.Net.Http;
using System.Net.Sockets;
using System.Text.Json;
using System.Threading;
using System.Threading.Tasks;

namespace Ofsf.ManagedMod;

internal sealed class LiveOfflineException : IOException { }

// Only numeric room IDs enter this transport. URLs and response bodies are process-local.
internal static class LiveHttp
{
    private const string Api = "api.live.bilibili.com";

    internal static bool PublicAddress(IPAddress address)
    {
        if (address.IsIPv4MappedToIPv6) address = address.MapToIPv4();
        if (IPAddress.IsLoopback(address)) return false;
        var b = address.GetAddressBytes();
        if (b.Length == 4)
        {
            if (b[0] is 0 or 10 or 127 or >= 224 || b[0] == 169 && b[1] == 254 ||
                b[0] == 172 && b[1] is >= 16 and <= 31 || b[0] == 100 && b[1] is >= 64 and <= 127 ||
                b[0] == 192 && (b[1] is 0 or 168 || b[1] == 88 && b[2] == 99) ||
                b[0] == 198 && (b[1] is 18 or 19 || b[1] == 51 && b[2] == 100) ||
                b[0] == 203 && b[1] == 0 && b[2] == 113) return false;
            return true;
        }
        // Global IPv6 unicast only. Exclude transition, special-purpose and documentation networks.
        return b.Length == 16 && address.ScopeId == 0 && (b[0] & 0xe0) == 0x20 &&
            !(b[0] == 0x20 && (b[1] == 2 || b[1] == 1 && (b[2] <= 1 || b[2] == 13 && b[3] == 184))) &&
            !(b[0] == 0x3f && b[1] == 0xff && b[2] < 16);
    }

    private static bool Cdn(string host) =>
        host is "bilivideo.com" or "bilivideo.cn" ||
        host.EndsWith(".bilivideo.com", StringComparison.OrdinalIgnoreCase) ||
        host.EndsWith(".bilivideo.cn", StringComparison.OrdinalIgnoreCase);

    internal static bool AllowedCdn(Uri uri) =>
        uri.IsAbsoluteUri && uri.Scheme == "https" && uri.Port == 443 &&
        uri.UserInfo.Length == 0 && uri.Fragment.Length == 0 && uri.HostNameType == UriHostNameType.Dns &&
        uri.OriginalString.Length <= 8192 && !uri.OriginalString.Contains('\\') && Cdn(uri.IdnHost);

    private static async ValueTask<Stream> ConnectAsync(SocketsHttpConnectionContext ctx, CancellationToken token)
    {
        var endpoint = ctx.DnsEndPoint;
        if (endpoint.Port != 443 || endpoint.Host != Api && !Cdn(endpoint.Host)) throw new IOException();
        // Connect to the checked address itself. TLS still verifies the original hostname.
        var addresses = await Dns.GetHostAddressesAsync(endpoint.Host).WaitAsync(token).ConfigureAwait(false);
        foreach (var ip in addresses)
        {
            if (!PublicAddress(ip)) continue;
            var socket = new Socket(ip.AddressFamily, SocketType.Stream, ProtocolType.Tcp);
            try
            {
                await socket.ConnectAsync(ip, 443, token).ConfigureAwait(false);
                return new NetworkStream(socket, true);
            }
            catch (SocketException) { socket.Dispose(); }
            catch { socket.Dispose(); throw; }
        }
        throw new IOException();
    }

    internal static HttpMessageHandler Transport() => new SocketsHttpHandler
    {
        UseCookies = false, AllowAutoRedirect = false, UseProxy = false,
        ConnectCallback = ConnectAsync, ConnectTimeout = TimeSpan.FromSeconds(10),
        MaxResponseHeadersLength = 32, MaxConnectionsPerServer = 2
    };

    private static async Task<HttpResponseMessage> OpenAsync(HttpClient client, Uri uri, CancellationToken token)
    {
        using var req = new HttpRequestMessage(HttpMethod.Get, uri);
        req.Headers.Referrer = new Uri("https://live.bilibili.com/");
        req.Headers.UserAgent.ParseAdd("Mozilla/5.0 BilibiliScreenModule/1.0");
        var rsp = await client.SendAsync(req, HttpCompletionOption.ResponseHeadersRead, token).ConfigureAwait(false);
        if (rsp.StatusCode == HttpStatusCode.OK) return rsp;
        rsp.Dispose();
        throw new IOException();
    }

    private static async Task<JsonElement> DataAsync(HttpClient client, string route, CancellationToken token)
    {
        const int limit = 2 * 1024 * 1024;
        using var response = await OpenAsync(client, new Uri("https://" + Api + "/" + route), token).ConfigureAwait(false);
        if (response.Content.Headers.ContentLength > limit) throw new InvalidDataException();
        using var stream = await response.Content.ReadAsStreamAsync(token).ConfigureAwait(false);
        using var data = new MemoryStream();
        var buffer = new byte[8192];
        for (;;)
        {
            int n = await stream.ReadAsync(buffer.AsMemory(), token).ConfigureAwait(false);
            if (n == 0) break;
            if (data.Length + n > limit) throw new InvalidDataException();
            data.Write(buffer, 0, n);
        }
        using var doc = JsonDocument.Parse(data.GetBuffer().AsMemory(0, (int)data.Length));
        if (doc.RootElement.GetProperty("code").GetInt32() != 0) throw new InvalidDataException();
        return doc.RootElement.GetProperty("data").Clone();
    }

    internal static async Task<Uri> ResolveAsync(HttpClient client, long room, CancellationToken token)
    {
        if (room is < 1 or > 999999999999) throw new ArgumentOutOfRangeException(nameof(room));
        var info = await DataAsync(client, "room/v1/Room/room_init?id=" + room.ToString(CultureInfo.InvariantCulture), token)
            .ConfigureAwait(false);
        var canonical = info.GetProperty("room_id").GetInt64();
        if (canonical < 1 || info.GetProperty("live_status").GetInt32() != 1) throw new LiveOfflineException();
        var play = await DataAsync(client, "xlive/web-room/v2/index/getRoomPlayInfo?room_id=" +
            canonical.ToString(CultureInfo.InvariantCulture) +
            "&protocol=0,1&format=0,1,2&codec=0&qn=150&platform=web&ptype=8", token).ConfigureAwait(false);
        foreach (var stream in play.GetProperty("playurl_info").GetProperty("playurl").GetProperty("stream").EnumerateArray())
        {
            if (stream.GetProperty("protocol_name").GetString() != "http_stream") continue;
            foreach (var format in stream.GetProperty("format").EnumerateArray())
            {
                if (format.GetProperty("format_name").GetString() != "flv") continue;
                foreach (var codec in format.GetProperty("codec").EnumerateArray())
                {
                    if (codec.GetProperty("codec_name").GetString() != "avc") continue;
                    string? path = codec.GetProperty("base_url").GetString();
                    if (path == null || !path.StartsWith("/", StringComparison.Ordinal) || path.StartsWith("//", StringComparison.Ordinal)) continue;
                    foreach (var infoUrl in codec.GetProperty("url_info").EnumerateArray())
                    {
                        string? host = infoUrl.GetProperty("host").GetString();
                        if (!Uri.TryCreate(host, UriKind.Absolute, out var domain) || !AllowedCdn(domain) ||
                            domain.PathAndQuery != "/") continue;
                        var extra = infoUrl.TryGetProperty("extra", out var query) ? query.GetString() : "";
                        if (Uri.TryCreate(host!.TrimEnd('/') + path + extra, UriKind.Absolute, out var uri) &&
                            AllowedCdn(uri) && uri.IdnHost == domain.IdnHost) return uri;
                    }
                }
            }
        }
        throw new InvalidDataException();
    }

    internal static async Task PlayAsync(HttpMessageHandler handler, long room,
        Func<byte[], double, CancellationToken, Task> emit, CancellationToken token)
    {
        using var client = new HttpClient(handler) { Timeout = Timeout.InfiniteTimeSpan };
        using var deadline = CancellationTokenSource.CreateLinkedTokenSource(token);
        deadline.CancelAfter(TimeSpan.FromSeconds(30));
        var uri = await ResolveAsync(client, room, deadline.Token).ConfigureAwait(false);
        using var response = await OpenAsync(client, uri, deadline.Token).ConfigureAwait(false);
        using var stream = await response.Content.ReadAsStreamAsync(deadline.Token).ConfigureAwait(false);
        deadline.CancelAfter(Timeout.InfiniteTimeSpan);
        await LiveMux.ReadAsync(stream, emit, token).ConfigureAwait(false);
    }
}
