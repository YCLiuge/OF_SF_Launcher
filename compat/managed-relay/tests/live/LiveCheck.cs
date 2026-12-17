#nullable enable
using System;
using System.Buffers.Binary;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Net;
using System.Net.Http;
using System.Runtime.InteropServices;
using System.Text;
using System.Text.Json;
using System.Threading;
using System.Threading.Tasks;
using Ofsf.ManagedMod;

internal static class LiveCheck
{
    private static void Check(bool value)
    {
        if (!value) throw new InvalidDataException("Fixture assertion failed");
    }

    [DllImport("LiveDecode", ExactSpelling = true)]
    private static extern int ReadTrack(byte[] data, int size, bool video, [Out] long[] stats);

    private static void CheckDecodedTimes(byte[] clip)
    {
        foreach (bool video in new[] { true, false })
        {
            var stats = new long[5];
            int result = ReadTrack(clip, clip.Length, video, stats);
            if (result < 0) throw new InvalidDataException($"Memory decode failed 0x{result:X8}");
            string name = video ? "video" : "audio";
            Console.WriteLine($"{name} frames={stats[0]} start={stats[1] / 10000.0:0.0}ms " +
                $"end={stats[3] / 10000.0:0.0}ms regressing={stats[4]}");
            Check(stats[0] == (video ? 50 : 94) && stats[1] == 0 && stats[4] == 0);
            // 94 whole 1024-sample AAC access units are 5.33ms longer than two seconds.
            Check(Math.Abs(stats[3] - 20000000L) < (video ? 10000 : 220000));
        }
    }

    // Force reads to split inside tag headers, payloads and PreviousTagSize.
    private sealed class ShortReads : MemoryStream
    {
        internal ShortReads(byte[] data) : base(data) { }
        public override ValueTask<int> ReadAsync(Memory<byte> data, CancellationToken token = default) =>
            base.ReadAsync(data[..Math.Min(7, data.Length)], token);
    }

    private sealed class Fake : HttpMessageHandler
    {
        internal int Requests;
        internal bool Offline, Redirect, Unsupported;
        internal byte[]? Stream;
        internal readonly TaskCompletionSource Opening = new(TaskCreationOptions.RunContinuationsAsynchronously);
        internal readonly TaskCompletionSource Cancelled = new(TaskCreationOptions.RunContinuationsAsynchronously);
        protected override Task<HttpResponseMessage> SendAsync(HttpRequestMessage req, CancellationToken token)
        {
            var url = req.RequestUri!;
            Check(req.Method == HttpMethod.Get && req.Headers.Authorization == null && !req.Headers.Contains("Cookie"));
            if (Requests == 2)
            {
                Check(url.AbsoluteUri == "https://live.bilivideo.com/example.flv?test=local");
                Requests++;
                Opening.TrySetResult();
                if (Stream == null) return WaitForCancellation(token);
                return Task.FromResult(new HttpResponseMessage(HttpStatusCode.OK) { Content = new ByteArrayContent(Stream) });
            }
            Check(url.Scheme == "https" && url.Host == "api.live.bilibili.com");
            if (Redirect) return Task.FromResult(new HttpResponseMessage(HttpStatusCode.Found));
            if (++Requests == 1)
            {
                Check(url.PathAndQuery == "/room/v1/Room/room_init?id=77");
                return Json(new { live_status = Offline ? 0 : 1, room_id = 12345 });
            }
            Check(url.PathAndQuery.StartsWith("/xlive/web-room/v2/index/getRoomPlayInfo?room_id=12345&"));
            var urls = new[] { "https://127.0.0.1", "https://cdn.bilivideo.cn.evil.test", "https://live.bilivideo.com" }
                .Select(host => new { host, extra = "?test=local" });
            var codec = new { codec_name = Unsupported ? "hevc" : "avc", base_url = "/example.flv", url_info = urls };
            var format = new { format_name = "flv", codec = new[] { codec } };
            var stream = new { protocol_name = "http_stream", format = new[] { format } };
            return Json(new { playurl_info = new { playurl = new { stream = new[] { stream } } } });
        }

        private async Task<HttpResponseMessage> WaitForCancellation(CancellationToken token)
        {
            try { await Task.Delay(Timeout.Infinite, token); throw new InvalidOperationException(); }
            finally { Cancelled.TrySetResult(); }
        }

        private static Task<HttpResponseMessage> Json(object data) =>
            Task.FromResult(new HttpResponseMessage(HttpStatusCode.OK)
            {
                Content = new StringContent(JsonSerializer.Serialize(new { code = 0, data }))
            });
    }

    private static async Task Reject<T>(Func<Task> action) where T : Exception
    {
        try { await action(); }
        catch (T) { return; }
        throw new InvalidDataException("Expected " + typeof(T).Name);
    }

    private static async Task Resolver()
    {
        using var sockets = (SocketsHttpHandler)LiveHttp.Transport();
        Check(!sockets.UseCookies && !sockets.AllowAutoRedirect && !sockets.UseProxy && sockets.ConnectCallback != null);
        Check(WatchLive.TryRoom("https://live.bilibili.com/77?from=local", out var id) && id == 77);
        foreach (var bad in new[] { "0", "-1", "９", "9999999999999", "http://live.bilibili.com/77",
            "https://user@live.bilibili.com/77", "https://evil.test/77", "https://live.bilibili.com/77/extra" })
            Check(!WatchLive.TryRoom(bad, out _));
        foreach (var bad in new[] { "http://cdn.bilivideo.com/", "https://127.0.0.1/",
            "https://user@cdn.bilivideo.cn/", "https://cdn.bilivideo.cn:8443/", "https://notbilivideo.com/",
            "https://cdn.bilivideo.cn.evil.test/", "https://cdn.bilivideo.com/#bad" })
            Check(!LiveHttp.AllowedCdn(new Uri(bad)));
        Check(LiveHttp.AllowedCdn(new Uri("https://live.bilivideo.cn/x.flv")));
        foreach (var bad in new[] { "127.0.0.1", "0.0.0.0", "169.254.169.254", "10.0.0.1", "192.168.1.1",
            "100.64.1.1", "172.16.1.1", "::1", "::ffff:10.0.0.1", "fe80::1", "fc00::1", "2001:db8::1" })
            Check(!LiveHttp.PublicAddress(IPAddress.Parse(bad)));
        Check(LiveHttp.PublicAddress(IPAddress.Parse("1.1.1.1")));
        Check(LiveHttp.PublicAddress(IPAddress.Parse("2606:4700:4700::1111")));

        async Task<Uri> Resolve(Fake source)
        {
            using var client = new HttpClient(source);
            return await LiveHttp.ResolveAsync(client, id, default);
        }
        var fake = new Fake();
        Check((await Resolve(fake)).AbsoluteUri == "https://live.bilivideo.com/example.flv?test=local");
        Check(fake.Requests == 2);
        await Reject<LiveOfflineException>(() => Resolve(new Fake { Offline = true }));
        await Reject<InvalidDataException>(() => Resolve(new Fake { Unsupported = true }));
        await Reject<IOException>(() => Resolve(new Fake { Redirect = true }));
    }

    private static async Task CheckTiming(byte[] source)
    {
        // Synthetic High profile SPS: 120 x 68 macroblocks, 4:2:0, crop four vertical units.
        var high = new LiveAvc(Convert.FromHexString("01640028FFE1000B67640028ACE501E0089F9501000468CA8F20"));
        Check(high.Width == 1920 && high.Height == 1080);

        // Model display reordering without asking the native decoder to interpret fake B slices.
        byte[] stream = source.ToArray();
        int frame = 0;
        for (int pos = 13; pos < stream.Length;)
        {
            int length = BinaryPrimitives.ReadInt32BigEndian(stream.AsSpan(pos)) & 0xffffff;
            if (stream[pos] == 9 && stream[pos + 12] == 1)
            {
                if (frame == 2) stream[pos + 15] = 40;
                if (frame == 3)
                {
                    stream[pos + 13] = stream[pos + 14] = 255;
                    stream[pos + 15] = 216; // -40 in signed 24-bit
                }
                frame++;
            }
            pos += 15 + length;
        }
        int clips = 0;
        await LiveMux.ReadAsync(new ShortReads(stream), (data, seconds, token) =>
        {
            if (++clips == 1)
            {
                int table = data.AsSpan().IndexOf(Encoding.ASCII.GetBytes("ctts"));
                int edit = data.AsSpan().IndexOf(Encoding.ASCII.GetBytes("elst"));
                int At(int offset) => BinaryPrimitives.ReadInt32BigEndian(data.AsSpan(offset));
                Check(table > 0 && At(table + 16) == 40 && At(table + 24) == 80 && At(table + 32) == 0);
                Check(edit > 0 && At(edit + 16) == 40);
            }
            return Task.CompletedTask;
        }, default);
        Check(clips == 3);
    }

    public static async Task Main()
    {
        await Resolver();
        var flv = File.ReadAllBytes("input.flv");
        await CheckTiming(flv);
        var clips = new List<byte[]>();
        Task Parse(byte[] bytes, CancellationToken token = default) =>
            LiveMux.ReadAsync(new ShortReads(bytes), (data, seconds, ct) =>
            {
                Check(seconds == 2 && Encoding.ASCII.GetString(data, 4, 4) == "ftyp");
                Check(data.AsSpan().IndexOf(Encoding.ASCII.GetBytes("avcC")) >= 0);
                Check(data.AsSpan().IndexOf(Encoding.ASCII.GetBytes("mp4a")) >= 0);
                int esds = data.AsSpan().IndexOf(Encoding.ASCII.GetBytes("esds"));
                int bytes = BinaryPrimitives.ReadInt32BigEndian(data.AsSpan(esds - 4));
                Check(data[esds + 8] == 3 && data[esds + 9] == bytes - 14);
                clips.Add(data);
                return Task.CompletedTask;
            }, token);
        await Parse(flv);
        Check(clips.Count == 3);
        foreach (var movie in clips) CheckDecodedTimes(movie);
        await Reject<OperationCanceledException>(() => Parse(flv, new CancellationToken(true)));
        await Reject<EndOfStreamException>(() => Parse(flv[..25]));
        foreach (int i in new[] { 0, 3, 4, 12, 13, 14, 24, 29, 34 })
        {
            byte[] corrupt = flv[..256];
            corrupt[i] = 255;
            await Reject<InvalidDataException>(() => Parse(corrupt));
        }

        string root = Path.GetFullPath("cache");
        var source = new Fake { Stream = File.ReadAllBytes("long.flv") };
        using var player = new WatchLive(77, root, () => source);
        Check(!player.Started && !player.Finished && !player.TryTake(out _) && !Directory.Exists(root));
        Check(source.Requests == 0);
        player.Start();
        player.Start();
        using var deadline = new CancellationTokenSource(15000);
        while (!player.Status.Contains("1/3")) await Task.Delay(10, deadline.Token);
        Check(source.Requests == 3 && !player.Status.Contains("test=local"));
        while (Directory.GetDirectories(root).Length != 3) await Task.Delay(10, deadline.Token);
        Check(player.TryTake(out var clip));
        Check(clip != null && clip.Seconds == 2 && Path.GetFileName(clip.Path) == "movie.mp4" &&
            Guid.TryParseExact(Path.GetFileName(Path.GetDirectoryName(clip.Path)), "N", out _));
        player.Dispose();
        player.Start();
        while (!player.Finished) await Task.Delay(10, deadline.Token);
        while (Directory.GetDirectories(root).Length != 1) await Task.Delay(10, deadline.Token);
        Check(source.Requests == 3);
        Check(File.ReadAllBytes(clip!.Path).SequenceEqual(clips[0]));
        // Simulate Media Foundation retaining a non-delete-sharing handle after Stop.
        using (var decoder = new FileStream(clip.Path, FileMode.Open, FileAccess.Read, FileShare.Read))
        {
            await Task.Run(clip.Dispose).WaitAsync(TimeSpan.FromSeconds(1));
            clip.Dispose();
            await Task.Delay(350, deadline.Token);
            Check(File.Exists(clip.Path));
        }
        while (Directory.EnumerateFileSystemEntries(root).Any()) await Task.Delay(10, deadline.Token);

        // A busy directory cannot cause a repeat deletion of the same pathname.
        var shared = await LiveClip.StoreAsync(root, clips[1], 2, deadline.Token);
        var folder = Path.GetDirectoryName(shared.Path)!;
        var marker = Path.Combine(folder, "other.txt");
        File.WriteAllText(marker, "preserve");
        shared.Dispose();
        while (File.Exists(shared.Path)) await Task.Delay(10, deadline.Token);
        File.WriteAllText(shared.Path, "replacement");
        shared.Dispose();
        await Task.Delay(350, deadline.Token);
        Check(File.ReadAllText(marker) == "preserve" && File.ReadAllText(shared.Path) == "replacement");
        File.Delete(shared.Path);
        File.Delete(marker);
        while (Directory.Exists(folder)) await Task.Delay(10, deadline.Token);
        Console.WriteLine("PASS locked clip cleanup, idempotent disposal and unrelated file preservation");
        var stalled = new Fake();
        using var pending = new WatchLive(77, root, () => stalled);
        pending.Start();
        await stalled.Opening.Task.WaitAsync(deadline.Token);
        pending.Dispose();
        await stalled.Cancelled.Task.WaitAsync(deadline.Token);
        Check(!Directory.EnumerateFileSystemEntries(root).Any());
        Console.WriteLine("PASS offline room -> CDN -> clips, parser boundaries, clip ownership, cancellation and queue cap");
    }
}
