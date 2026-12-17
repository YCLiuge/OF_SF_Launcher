#nullable enable
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Globalization;
using System.Net.Http;
using System.Runtime.InteropServices;
using System.Threading;
using System.Threading.Tasks;
using Ofsf.ManagedMod;

// Opt-in public smoke test. No disk writes, no exception messages or response payloads.
internal static class LiveProbe
{
    private sealed class Audit : DelegatingHandler
    {
        internal string Stage = "start";
        internal Audit() : base(LiveHttp.Transport()) { }
        protected override async Task<HttpResponseMessage> SendAsync(HttpRequestMessage request, CancellationToken token)
        {
            Stage = request.RequestUri!.Host == "api.live.bilibili.com"
                ? request.RequestUri.AbsolutePath.EndsWith("room_init") ? "room" : "play" : "media";
            var response = await base.SendAsync(request, token).ConfigureAwait(false);
            Console.WriteLine($"{Stage} HTTP {(int)response.StatusCode}");
            return response;
        }
    }

    [DllImport("LiveDecode", ExactSpelling = true)]
    private static extern int ReadTrack(byte[] data, int size, bool video, [Out] long[] stats);

    private static bool Decode(byte[] clip, double seconds)
    {
        bool valid = true;
        Console.WriteLine($"clip duration={Math.Round(seconds * 1000)}ms");
        foreach (bool video in new[] { true, false })
        {
            var stats = new long[5];
            int result = ReadTrack(clip, clip.Length, video, stats);
            string name = video ? "video" : "audio";
            if (result < 0)
            {
                Console.WriteLine($"{name} decode error=0x{result:X8}");
                valid = false;
                continue;
            }
            Console.WriteLine($"{name} frames={stats[0]} start={stats[1] / 10000.0:0.0}ms " +
                $"end={stats[3] / 10000.0:0.0}ms regressing={stats[4]}");
            valid &= stats[0] > 1 && stats[4] == 0;
        }
        return valid;
    }

    public static async Task<int> Main(string[] args)
    {
        if (args.Length != 1 || !long.TryParse(args[0], NumberStyles.None, CultureInfo.InvariantCulture,
                out var room) || room is < 1 or > 999999999999) return 2;
        using var limit = new CancellationTokenSource(TimeSpan.FromSeconds(35));
        var clips = new List<(byte[] data, double seconds)>();
        Task Take(byte[] data, double seconds, CancellationToken token)
        {
            token.ThrowIfCancellationRequested();
            clips.Add((data, seconds));
            if (clips.Count == 2) limit.Cancel();
            return Task.CompletedTask;
        }

        using var audit = new Audit();
        try { await LiveHttp.PlayAsync(audit, room, Take, limit.Token); }
        catch (OperationCanceledException) when (clips.Count == 2) { }
        catch (Exception e)
        {
            var frame = new StackTrace(e, true).GetFrame(0);
            Console.WriteLine($"stage={audit.Stage} failure={e.GetType().Name} cause={e.GetBaseException().GetType().Name} " +
                $"at={frame?.GetMethod()?.Name} line={frame?.GetFileLineNumber()}");
        }
        limit.Cancel();
        bool valid = clips.Count == 2;
        foreach (var (data, seconds) in clips)
        {
            try { valid &= Decode(data, seconds); }
            finally { Array.Clear(data); }
        }
        return valid ? 0 : 1;
    }
}
