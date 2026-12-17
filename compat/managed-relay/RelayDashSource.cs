#nullable enable
using System;
using System.Globalization;
using System.IO;
using System.Threading;
using System.Threading.Tasks;
using Newtonsoft.Json.Linq;

namespace BilibiliScreenModule;

internal sealed partial class BilibiliSource
{
    private async Task<string> ResolveDashAsync(string bvid, long cid, int quality, CancellationToken token)
    {
        Status = "正在获取 B 站分离音视频轨…";
        string query = "https://api.bilibili.com/x/player/playurl?bvid=" + bvid +
            "&cid=" + cid.ToString(CultureInfo.InvariantCulture) +
            "&qn=" + quality.ToString(CultureInfo.InvariantCulture) +
            "&fnval=16&fnver=0&fourk=0&prefer_codec_type=7";
        var play = await GetApiAsync(query, token).ConfigureAwait(false);
        var tracks = DashMedia.Select(play["dash"] as JObject, quality) ?? throw new InvalidDataException();
        string file = await CacheDashAsync(tracks, token).ConfigureAwait(false);
        token.ThrowIfCancellationRequested();
        Volatile.Write(ref localMedia, file);
        Volatile.Write(ref upstream, null);
        RetireCache(Path.GetDirectoryName(file));
        ActualQuality = tracks.Quality;
        PlaybackMode = "DashLocal";
        Status = "本机音视频合并完成";
        return localUrl;
    }
}
