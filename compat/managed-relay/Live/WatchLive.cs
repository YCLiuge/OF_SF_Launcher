#nullable enable
using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Net.Http;
using System.Threading;
using System.Threading.Tasks;

namespace Ofsf.ManagedMod;

// A player owns a dequeued clip until its decoder has released the local file.
internal sealed class LiveClip : IDisposable
{
    private int cleanupStarted;
    private DateTime? written;
    internal string Path { get; }
    internal double Seconds { get; }
    private LiveClip(string path, double seconds) { Path = path; Seconds = seconds; }

    internal static async Task<LiveClip> StoreAsync(string root, byte[] movie, double seconds, CancellationToken token)
    {
        string folder = System.IO.Path.Combine(root, Guid.NewGuid().ToString("N"));
        Directory.CreateDirectory(folder);
        string path = System.IO.Path.Combine(folder, "movie.mp4");
        LiveClip? clip = null;
        try
        {
            await using (var file = new FileStream(path, FileMode.CreateNew, FileAccess.Write,
                FileShare.None, 65536, FileOptions.Asynchronous))
            {
                // Only claim the file after CreateNew succeeds. Failed writes also need cleanup.
                clip = new LiveClip(path, seconds);
                await file.WriteAsync(movie.AsMemory(), token).ConfigureAwait(false);
            }
            if (OperatingSystem.IsWindows()) clip.written = File.GetLastWriteTimeUtc(path);
            return clip;
        }
        catch
        {
            if (clip != null) clip.Dispose();
            else
            {
                try { Directory.Delete(folder); }
                catch (IOException) { }
                catch (UnauthorizedAccessException) { }
            }
            throw;
        }
    }

    public void Dispose()
    {
        if (OperatingSystem.IsWindows())
        {
            if (Interlocked.Exchange(ref cleanupStarted, 1) != 0) return;
            // A native decoder can release its file handle after Stop returns.
            // Never wait on the game thread or cancel cleanup with the live stream.
            long deadline = Environment.TickCount64 + 8000;
            _ = Task.Run(() => CleanupAsync(deadline));
            return;
        }
        try
        {
            File.Delete(Path);
            Directory.Delete(System.IO.Path.GetDirectoryName(Path)!);
        }
        catch (IOException) { }
        catch (UnauthorizedAccessException) { }
    }

    private async Task CleanupAsync(long deadline)
    {
        string folder = System.IO.Path.GetDirectoryName(Path)!;
        bool removeFile = true;
        for (int attempt = 0; attempt < 7; attempt++)
        {
            if (attempt > 0) await Task.Delay(100 << (attempt - 1)).ConfigureAwait(false);
            if (Environment.TickCount64 >= deadline) return;
            try
            {
                if ((File.GetAttributes(folder) & FileAttributes.ReparsePoint) != 0) return;
                if (removeFile)
                {
                    // Never scan the cache or revisit the file after a successful deletion.
                    if (written.HasValue && File.GetLastWriteTimeUtc(Path) != written.Value) return;
                    File.Delete(Path);
                    removeFile = false;
                }
                Directory.Delete(folder); // Non-recursive: leave any unrelated entries untouched.
                return;
            }
            catch (DirectoryNotFoundException) { return; }
            catch (FileNotFoundException) { return; }
            catch (IOException) { }
            catch (UnauthorizedAccessException) { }
        }
    }
}

internal sealed class WatchLive : IDisposable
{
    private readonly string root;
    private readonly Func<HttpMessageHandler> transport;
    private readonly object gate = new();
    private readonly Queue<LiveClip> queue = new();
    private readonly CancellationTokenSource stop = new();
    private bool disposed, started, done;
    private volatile string status = "等待加入直播";

    internal long RoomId { get; }
    internal bool Started { get { lock (gate) return started; } }
    internal bool Finished { get { lock (gate) return done && queue.Count == 0; } }
    internal string Status => status;

    internal static bool TryRoom(string? text, out long roomId)
    {
        roomId = 0;
        if (string.IsNullOrWhiteSpace(text) || text.Length > 2048) return false;
        string id = text.Trim();
        if (id.StartsWith("https://", StringComparison.OrdinalIgnoreCase))
        {
            if (!Uri.TryCreate(id, UriKind.Absolute, out var url) || url.Host != "live.bilibili.com" ||
                !url.IsDefaultPort || url.UserInfo != "" || id.Contains('\\')) return false;
            id = url.AbsolutePath.Trim('/');
        }
        if (id.Length is 0 or > 12) return false;
        foreach (char c in id) if (c < '0' || c > '9') return false;
        return long.TryParse(id, NumberStyles.None, CultureInfo.InvariantCulture, out roomId) && roomId > 0;
    }

    internal WatchLive(long roomId, string cacheRoot) : this(roomId, cacheRoot, LiveHttp.Transport) { }

    // Offline fixtures replace only the transport. Room parsing and endpoint checks still run.
    internal WatchLive(long roomId, string cacheRoot, Func<HttpMessageHandler> transport)
    {
        if (roomId is < 1 or > 999999999999) throw new ArgumentOutOfRangeException(nameof(roomId));
        if (!Path.IsPathFullyQualified(cacheRoot)) throw new ArgumentException("Expected absolute cache directory.");
        RoomId = roomId;
        root = Path.GetFullPath(cacheRoot);
        this.transport = transport;
    }

    // Construction, parsing and a background relay connection must not initiate a download.
    internal void Start()
    {
        lock (gate)
        {
            if (disposed || started) return;
            started = true;
            status = "正在连接直播…";
            _ = Task.Run(RunAsync);
        }
    }

    internal bool TryTake(out LiveClip? clip)
    {
        lock (gate) return queue.TryDequeue(out clip);
    }

    private async Task PublishAsync(byte[] movie, double seconds, CancellationToken token)
    {
        token.ThrowIfCancellationRequested();
        var clip = await LiveClip.StoreAsync(root, movie, seconds, token).ConfigureAwait(false);
        LiveClip? stale = clip;
        try
        {
            lock (gate)
            {
                if (disposed) return;
                // Slow or suspended players skip stale clips, never an unbounded backlog.
                stale = queue.Count == 3 ? queue.Dequeue() : null;
                queue.Enqueue(clip);
                status = "直播中";
            }
        }
        finally { stale?.Dispose(); }
    }

    private async Task RunAsync()
    {
        var token = stop.Token;
        try
        {
            for (int attempt = 0; ; ++attempt)
            {
                token.ThrowIfCancellationRequested();
                try
                {
                    await LiveHttp.PlayAsync(transport(), RoomId, PublishAsync, token).ConfigureAwait(false);
                }
                catch (LiveOfflineException) { status = "该直播间未开播或正在轮播"; return; }
                catch (OperationCanceledException) when (token.IsCancellationRequested) { return; }
                catch (Exception) { /* Never expose an endpoint, signed query or transport error. */ }
                if (attempt >= 3) { status = "直播中断或格式不支持，请重连直播"; return; }
                int delay = 5 << attempt;
                status = $"等待直播信号，{delay} 秒后重试（{attempt + 1}/3）";
                await Task.Delay(delay * 1000, token).ConfigureAwait(false);
            }
        }
        catch (OperationCanceledException) when (token.IsCancellationRequested) { }
        finally
        {
            lock (gate) { done = true; stop.Dispose(); }
        }
    }

    public void Dispose()
    {
        lock (gate)
        {
            if (disposed) return;
            disposed = true;
            if (!done) stop.Cancel();
            if (!started) { done = true; stop.Dispose(); }
            while (queue.TryDequeue(out var clip)) clip.Dispose();
        }
    }
}
