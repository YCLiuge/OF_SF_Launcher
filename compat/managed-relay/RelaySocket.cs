#nullable enable
using System;
using System.IO;
using System.Linq;
using System.Net;
using System.Net.Http;
using System.Net.Security;
using System.Net.WebSockets;
using System.Security.Authentication;
using System.Security.Cryptography;
using System.Text;
using System.Threading;
using System.Threading.Tasks;

namespace Ofsf.ManagedMod;

// .NET 6 ClientWebSocket cannot take a redirect-disabled HttpMessageInvoker.
// Do just the HTTP/1.1 upgrade here and use the framework WebSocket for framing.
internal sealed class RelaySocket : Stream
{
    private readonly HttpMessageInvoker http;
    private readonly HttpResponseMessage upgrade;
    private readonly WebSocket ws;
    private readonly byte[] buffer = new byte[PlayerWire.Limit + 1];
    private readonly SemaphoreSlim writer = new(1, 1);
    private int at, count, disposed;

    private RelaySocket(HttpMessageInvoker http, HttpResponseMessage upgrade, Stream socket)
    {
        this.http = http;
        this.upgrade = upgrade;
        ws = WebSocket.CreateFromStream(socket, false, PlayerWire.Subprotocol, Timeout.InfiniteTimeSpan);
    }

    internal static SslClientAuthenticationOptions Tls(byte[]? pin)
    {
        var options = new SslClientAuthenticationOptions
        {
            EnabledSslProtocols = SslProtocols.Tls12 | SslProtocols.Tls13
        };
        // Without a pin the default handler enforces both the platform chain
        // and the endpoint hostname. Never fall back after a pin mismatch.
        if (pin != null)
            options.RemoteCertificateValidationCallback = (_, cert, chain, errors) =>
                PlayerTls.AcceptPinned(cert, chain, errors, pin);
        return options;
    }

    internal static async Task<RelaySocket> OpenAsync(Uri endpoint, byte[]? pin, byte[] ticket, uint channel, CancellationToken token)
    {
        if (pin == null && !RelayLink.SystemOrigin(endpoint))
            throw new ArgumentException("Unverified system TLS origin.");
        var http = new HttpMessageInvoker(new SocketsHttpHandler
        {
            AllowAutoRedirect = false, UseProxy = false, UseCookies = false, MaxResponseHeadersLength = 8,
            SslOptions = Tls(pin)
        });
        HttpResponseMessage? reply = null;
        RelaySocket? relay = null;
        try
        {
            var target = new UriBuilder(endpoint) { Scheme = "https", Port = endpoint.Port }.Uri;
            using var request = new HttpRequestMessage(HttpMethod.Get, target)
            {
                Version = HttpVersion.Version11, VersionPolicy = HttpVersionPolicy.RequestVersionExact
            };
            string key = Convert.ToBase64String(RandomNumberGenerator.GetBytes(16));
            request.Headers.Add("Connection", "Upgrade");
            request.Headers.Add("Upgrade", "websocket");
            request.Headers.Add("Sec-WebSocket-Version", "13");
            request.Headers.Add("Sec-WebSocket-Key", key);
            request.Headers.Add("Sec-WebSocket-Protocol", PlayerWire.Subprotocol);
            reply = await http.SendAsync(request, token).ConfigureAwait(false);
            string accept = Convert.ToBase64String(SHA1.HashData(Encoding.ASCII.GetBytes(
                key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11")));
            bool Header(string field, string expected) =>
                reply.Headers.TryGetValues(field, out var values) && values.SequenceEqual(new[] { expected });
            if (reply.StatusCode != HttpStatusCode.SwitchingProtocols || reply.Version != HttpVersion.Version11 ||
                !reply.Headers.Connection.Contains("Upgrade", StringComparer.OrdinalIgnoreCase) ||
                !string.Equals(reply.Headers.Upgrade.SingleOrDefault()?.Name, "websocket", StringComparison.OrdinalIgnoreCase) ||
                !Header("Sec-WebSocket-Accept", accept) || !Header("Sec-WebSocket-Protocol", PlayerWire.Subprotocol) ||
                reply.Headers.Contains("Sec-WebSocket-Extensions"))
                throw new InvalidDataException("Realm relay upgrade rejected.");
            relay = new RelaySocket(http, reply, await reply.Content.ReadAsStreamAsync(token).ConfigureAwait(false));
            await relay.Start(ticket, channel, token).ConfigureAwait(false);
            return relay;
        }
        catch
        {
            if (relay != null) relay.Dispose();
            else { reply?.Dispose(); http.Dispose(); }
            throw;
        }
    }

    private async Task Start(byte[] ticket, uint channel, CancellationToken token)
    {
        // ClientMessage{request_id:1, open_relay:{ticket}}. Avoid secondary
        // MemoryStream copies of the opaque ticket and wipe this frame after send.
        byte[] request = new byte[38];
        new byte[] { 8, 1, 34, 34, 10, 32 }.CopyTo(request, 0);
        ticket.CopyTo(request, 6);
        try { await ws.SendAsync(request.AsMemory(), WebSocketMessageType.Binary, true, token).ConfigureAwait(false); }
        finally { CryptographicOperations.ZeroMemory(request); }
        // Accept exactly the v1 ServerMessage Reply for the current physical channel.
        var expected = Proto.Build(s => s.Bytes(1, Proto.Build(r =>
        {
            r.Number(1, 1);
            r.Bytes(5, Proto.Build(m => m.Number(1, channel)));
        })));
        int size = await Packet(token).ConfigureAwait(false);
        if (!buffer.AsSpan(0, size).SequenceEqual(expected)) throw new InvalidDataException("Relay channel rejected.");
    }

    private async Task<int> Packet(CancellationToken token)
    {
        using var idle = CancellationTokenSource.CreateLinkedTokenSource(token);
        idle.CancelAfter(TimeSpan.FromSeconds(45));
        int size = 0;
        while (true)
        {
            var part = await ws.ReceiveAsync(buffer.AsMemory(size), idle.Token).ConfigureAwait(false);
            if (part.MessageType == WebSocketMessageType.Close) { Dispose(); return 0; }
            size += part.Count;
            if (part.MessageType != WebSocketMessageType.Binary || size > PlayerWire.Limit)
                throw new InvalidDataException("Invalid relay message.");
            if (!part.EndOfMessage) continue;
            if (size == 0) throw new InvalidDataException("Empty relay message.");
            return size;
        }
    }

    public override async ValueTask<int> ReadAsync(Memory<byte> bytes, CancellationToken token = default)
    {
        token.ThrowIfCancellationRequested();
        if (bytes.IsEmpty || !CanRead) return 0;
        if (at == count)
        {
            count = await Packet(token).ConfigureAwait(false);
            at = 0;
        }
        int n = Math.Min(count - at, bytes.Length);
        buffer.AsMemory(at, n).CopyTo(bytes);
        at += n;
        return n;
    }

    public override async ValueTask WriteAsync(ReadOnlyMemory<byte> bytes, CancellationToken token = default)
    {
        using var timeout = CancellationTokenSource.CreateLinkedTokenSource(token);
        timeout.CancelAfter(TimeSpan.FromSeconds(8));
        await writer.WaitAsync(timeout.Token).ConfigureAwait(false);
        try
        {
            if (!CanWrite) throw new IOException("Relay closed.");
            while (!bytes.IsEmpty)
            {
                int n = Math.Min(PlayerWire.Limit, bytes.Length);
                await ws.SendAsync(bytes[..n], WebSocketMessageType.Binary, true, timeout.Token).ConfigureAwait(false);
                bytes = bytes[n..];
            }
        }
        finally { writer.Release(); }
    }

    private async Task Finish()
    {
        using var timeout = new CancellationTokenSource(TimeSpan.FromMilliseconds(500));
        try
        {
            await writer.WaitAsync(timeout.Token).ConfigureAwait(false);
            try
            {
                if (ws.State is WebSocketState.Open or WebSocketState.CloseReceived)
                    await ws.CloseOutputAsync(WebSocketCloseStatus.NormalClosure, "", timeout.Token).ConfigureAwait(false);
            }
            finally { writer.Release(); }
        }
        catch (Exception ex) when (ex is IOException or WebSocketException or OperationCanceledException or InvalidOperationException) { }
        finally { ws.Dispose(); upgrade.Dispose(); http.Dispose(); }
    }

    protected override void Dispose(bool disposing)
    {
        if (disposing && Interlocked.Exchange(ref disposed, 1) == 0) _ = Finish();
        base.Dispose(disposing);
    }

    public override Task<int> ReadAsync(byte[] bytes, int offset, int length, CancellationToken token) =>
        ReadAsync(bytes.AsMemory(offset, length), token).AsTask();
    public override Task WriteAsync(byte[] bytes, int offset, int length, CancellationToken token) =>
        WriteAsync(bytes.AsMemory(offset, length), token).AsTask();
    public override bool CanRead => Volatile.Read(ref disposed) == 0;
    public override bool CanWrite => CanRead;
    public override bool CanSeek => false;
    public override void Flush() { }
    public override Task FlushAsync(CancellationToken token) => Task.CompletedTask;
    public override int Read(byte[] b, int o, int n) => throw new NotSupportedException();
    public override void Write(byte[] b, int o, int n) => throw new NotSupportedException();
    public override long Length => throw new NotSupportedException();
    public override long Position { get => throw new NotSupportedException(); set => throw new NotSupportedException(); }
    public override long Seek(long offset, SeekOrigin origin) => throw new NotSupportedException();
    public override void SetLength(long value) => throw new NotSupportedException();
}
