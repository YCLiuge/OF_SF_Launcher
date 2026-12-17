#nullable enable
using System;
using System.Buffers.Binary;
using System.Collections.Generic;
using System.IO;
using System.Threading;
using System.Threading.Tasks;

namespace Ofsf.ManagedMod;

// Remux complete FLV access units, never decode or transcode in the game process.
internal sealed partial class LiveMux
{
    private const int MaxBytes = 16 * 1024 * 1024;
    private const int MaxDuration = 15000;
    private readonly record struct Frame(uint Dts, int Cts, bool Key, byte[] Data);
    private readonly List<Frame> video = new(), audio = new();
    private LiveAvc? avc;
    private byte[]? asc;
    private int rate, channels, buffered;

    internal static async Task ReadAsync(Stream input, Func<byte[], double, CancellationToken, Task> emit,
        CancellationToken token)
    {
        using var watchdog = CancellationTokenSource.CreateLinkedTokenSource(token);
        watchdog.CancelAfter(TimeSpan.FromSeconds(30));
        var mux = new LiveMux();
        var head = new byte[11];
        await ReadAll(input, head.AsMemory(0, 9), watchdog.Token).ConfigureAwait(false);
        uint offset = BinaryPrimitives.ReadUInt32BigEndian(head.AsSpan(5));
        if (head[0] != 'F' || head[1] != 'L' || head[2] != 'V' || head[3] != 1 ||
            head[4] is not (1 or 5) || offset is < 9 or > 4096) throw new InvalidDataException();
        if (offset > 9) await ReadAll(input, new byte[offset - 9], watchdog.Token).ConfigureAwait(false);
        var tail = new byte[4];
        await ReadAll(input, tail, watchdog.Token).ConfigureAwait(false);
        if (BinaryPrimitives.ReadUInt32BigEndian(tail) != 0) throw new InvalidDataException();

        byte[] buffer = new byte[65536];
        while (await ReadAll(input, head, watchdog.Token, true).ConfigureAwait(false))
        {
            int size = U24(head, 1);
            if (head[0] is not (8 or 9 or 18) || U24(head, 8) != 0 || size is 0 or > 4194304)
                throw new InvalidDataException();
            uint dts = (uint)U24(head, 4) | ((uint)head[7] << 24);
            if (buffer.Length < size) buffer = new byte[Math.Max(size, buffer.Length * 2)];
            await ReadAll(input, buffer.AsMemory(0, size), watchdog.Token).ConfigureAwait(false);
            await ReadAll(input, tail, watchdog.Token).ConfigureAwait(false);
            if (BinaryPrimitives.ReadUInt32BigEndian(tail) != 11 + size) throw new InvalidDataException();
            var clip = mux.Tag(head[0], dts, buffer.AsSpan(0, size));
            if (clip.HasValue)
            {
                await emit(clip.Value.Bytes, clip.Value.Ms / 1000.0, watchdog.Token).ConfigureAwait(false);
                watchdog.CancelAfter(TimeSpan.FromSeconds(30));
            }
        }
        if (mux.video.Count > 1)
        {
            var last = mux.video[^1].Dts;
            int duration = Delta(last, mux.video[0].Dts) + Math.Clamp(Delta(last, mux.video[^2].Dts), 1, 250);
            await emit(mux.Complete(duration), duration / 1000.0, watchdog.Token).ConfigureAwait(false);
        }
    }

    private static async Task<bool> ReadAll(Stream input, Memory<byte> data, CancellationToken token, bool eof = false)
    {
        while (!data.IsEmpty)
        {
            token.ThrowIfCancellationRequested();
            int n = await input.ReadAsync(data, token).ConfigureAwait(false);
            if (n == 0)
            {
                if (eof) return false;
                throw new EndOfStreamException();
            }
            eof = false;
            data = data[n..];
        }
        return true;
    }

    private static int U24(ReadOnlySpan<byte> b, int i) => b[i] << 16 | b[i + 1] << 8 | b[i + 2];
    private static int Delta(uint value, uint origin) => unchecked((int)(value - origin));

    private void Reset()
    {
        video.Clear();
        audio.Clear();
        buffered = 0;
    }

    private void Add(List<Frame> frames, uint dts, int cts, bool key, ReadOnlySpan<byte> data)
    {
        if (data.IsEmpty || frames.Count >= 2048 || buffered + data.Length > MaxBytes ||
            frames.Count != 0 && Delta(dts, frames[^1].Dts) <= 0) throw new InvalidDataException();
        buffered += data.Length;
        frames.Add(new Frame(dts, cts, key, data.ToArray()));
    }

    private (byte[] Bytes, int Ms)? Tag(int kind, uint dts, ReadOnlySpan<byte> data)
    {
        if (kind == 18) return null;
        if (kind == 8)
        {
            if (data.Length < 3 || (data[0] >> 4) != 10) throw new InvalidDataException();
            if (data[1] == 0)
            {
                var config = data[2..];
                if (config.Length is < 2 or > 64 || (config[0] >> 3) != 2 || (config[1] & 7) != 0)
                    throw new InvalidDataException(); // AAC-LC, 1024 samples/access unit
                int index = (config[0] & 7) * 2 + (config[1] >> 7);
                channels = (config[1] >> 3) & 15;
                if (index is < 3 or > 12 || channels is not (1 or 2)) throw new InvalidDataException();
                rate = new[] { 48000, 44100, 32000, 24000, 22050, 16000, 12000, 11025, 8000, 7350 }[index - 3];
                if (asc != null && !config.SequenceEqual(asc)) Reset();
                asc = config.ToArray();
            }
            else if (data[1] == 1)
            {
                if (asc != null && video.Count != 0 && Delta(dts, video[0].Dts) >= 0)
                    Add(audio, dts, 0, false, data[2..]);
            }
            else throw new InvalidDataException();
            return null;
        }

        if (data.Length < 5 || data[0] is not (0x17 or 0x27)) throw new InvalidDataException();
        if (data[1] == 0)
        {
            if (avc == null || !data[5..].SequenceEqual(avc.Config))
            {
                Reset();
                avc = new LiveAvc(data[5..]);
            }
            return null;
        }
        if (data[1] == 2) return null;
        if (data[1] != 1 || avc == null) throw new InvalidDataException();
        bool idr = avc.IsIdr(data[5..]);
        if (!idr && video.Count == 0) return null;
        int cts = U24(data, 2) << 8 >> 8; // signed 24-bit composition offset
        if (cts is < -2000 or > 2000) throw new InvalidDataException();
        (byte[], int)? result = null;
        if (video.Count != 0)
        {
            int ms = Delta(dts, video[0].Dts);
            if (ms > MaxDuration || Delta(dts, video[^1].Dts) <= 0) throw new InvalidDataException();
            if (idr && ms >= 1800) result = (Complete(ms), ms);
        }
        Add(video, dts, cts, idr, data[5..]);
        return result;
    }

    private byte[] Complete(int ms)
    {
        // AAC packets may have arrived before the video IDR at the same timestamp.
        int count = 0;
        while (count < audio.Count && Delta(audio[count].Dts, video[0].Dts) < ms) count++;
        var movie = WriteMovie(ms, count);
        video.Clear();
        audio.RemoveRange(0, count);
        buffered = 0;
        foreach (var packet in audio) buffered += packet.Data.Length;
        return movie;
    }
}
