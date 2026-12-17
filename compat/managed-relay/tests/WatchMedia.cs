// Feed the candidate host synthetic CDN responses, then let Windows decode
// the actual loopback URL. No credentials, real media or internet required.
using System;
using System.Diagnostics;
using System.IO;
using System.Net;
using System.Net.Http;
using System.Net.Http.Headers;
using System.Reflection;
using System.Text.Json;
using System.Threading;
using System.Threading.Tasks;

internal sealed class WatchMedia : HttpMessageHandler
{
    private readonly string extension;
    private readonly byte[]? movie;
    private WatchMedia(string extension, byte[]? movie) => (this.extension, this.movie) = (extension, movie);

    internal static async Task Verify(Assembly host)
    {
        using var deadline = new CancellationTokenSource(TimeSpan.FromSeconds(50));
        var token = deadline.Token;
        var source = host.GetType("BilibiliScreenModule.BilibiliSource", true)!;
        var ctor = source.GetConstructor(BindingFlags.NonPublic | BindingFlags.Instance, null,
            new[] { typeof(HttpMessageHandler), typeof(bool) }, null)!;
        using var http = new HttpClient(new HttpClientHandler { UseProxy = false });
        foreach (string suffix in new[] { "", "f" })
        {
            byte[]? movie = null;
            foreach (string mode in new[] { "DashLocal", "ProgressiveProxy" })
            {
                using var resolver = (IDisposable)ctor.Invoke(new object[] { new WatchMedia(suffix, movie), true });
                var result = (Task<string>)source.GetMethod("ResolveAsync")!.Invoke(resolver,
                    new object[] { "BV1ab23cd45E", 1, token, 64 })!;
                var url = await result;
                if (!url.StartsWith("http://127.0.0.1:", StringComparison.Ordinal) ||
                    (string)source.GetProperty("PlaybackMode")!.GetValue(resolver)! != mode)
                    throw new InvalidDataException();
                movie ??= await http.GetByteArrayAsync(url, token);
                Console.WriteLine($"Checking {mode}, {(suffix == "" ? "plain" : "fragmented")} source");
                using var child = Process.Start(new ProcessStartInfo(Path.GetFullPath("WatchMedia.exe"))
                { UseShellExecute = false, CreateNoWindow = true, RedirectStandardOutput = true, ArgumentList = { url } })!;
                try { await child.WaitForExitAsync(token); }
                finally { if (!child.HasExited) child.Kill(); }
                Console.Write(await child.StandardOutput.ReadToEndAsync());
                if (child.ExitCode != 0) throw new InvalidDataException();
                string? cache = (string?)source.GetField("localMedia", BindingFlags.Instance | BindingFlags.NonPublic)!
                    .GetValue(resolver);
                resolver.Dispose();
                if (cache != null)
                    while (Directory.Exists(Path.GetDirectoryName(cache))) await Task.Delay(20, token);
            }
        }
        Console.WriteLine("PASS native media decode and cache release");
    }

    protected override Task<HttpResponseMessage> SendAsync(HttpRequestMessage request, CancellationToken token)
    {
        var uri = request.RequestUri!;
        if (uri.Scheme != "https" || request.Headers.Referrer?.AbsoluteUri != "https://www.bilibili.com/" ||
            request.Headers.Contains("Cookie") || request.Headers.UserAgent.Count == 0) throw new InvalidDataException();
        const string root = "https://example.bilivideo.com/";
        if (uri.Host == "api.bilibili.com")
        {
            if (uri.AbsolutePath.EndsWith("/view")) return Json(new { pages = new[] { new { cid = 42 } } });
            if (movie != null) return Json(new { format = "mp4", durl = new[] { new { url = root + "movie" } } });
            if (!uri.Query.Contains("&fnval=16&")) return Json(new { format = "flv" });
            return Json(new { dash = new
            {
                video = new[] { new { id = 32, codecid = 7, codecs = "avc1", baseUrl = root + "v" } },
                audio = new[] { new { codecs = "mp4a.40.2", baseUrl = root + "a" } }
            } });
        }
        if (uri.Host != "example.bilivideo.com") throw new InvalidDataException();
        byte[] data = uri.AbsolutePath switch
        {
            "/v" => File.ReadAllBytes("v" + extension + ".mp4"),
            "/a" => File.ReadAllBytes("a" + extension + ".mp4"),
            "/movie" => movie!,
            _ => throw new InvalidDataException()
        };
        foreach (var range in request.Headers.Range?.Ranges ?? Array.Empty<RangeItemHeaderValue>())
        {
            int start = checked((int)(range.From ?? 0));
            int end = (int)Math.Min(range.To ?? data.Length - 1, data.Length - 1);
            var content = new ByteArrayContent(data, start, end - start + 1);
            content.Headers.ContentRange = new ContentRangeHeaderValue(start, end, data.Length);
            return Task.FromResult(new HttpResponseMessage(HttpStatusCode.PartialContent) { Content = content });
        }
        return Task.FromResult(new HttpResponseMessage(HttpStatusCode.OK) { Content = new ByteArrayContent(data) });
    }

    private static Task<HttpResponseMessage> Json(object data) => Task.FromResult(new HttpResponseMessage(HttpStatusCode.OK)
        { Content = new StringContent(JsonSerializer.Serialize(new { code = 0, data })) });
}
