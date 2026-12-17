#nullable enable
using System;
using System.Buffers.Binary;
using System.IO;
using System.Text;

namespace Ofsf.ManagedMod;

internal sealed partial class LiveMux
{
    // Each file is an independent ISO BMFF movie. One contiguous chunk per track
    // keeps the index small and lets a native file decoder seek without a server.
    private byte[] WriteMovie(int ms, int audioCount)
    {
        var av = avc ?? throw new InvalidDataException();
        using var file = new MemoryStream(buffered + 131072);
        void U8(int n) => file.WriteByte((byte)n);
        void U16(int n) { U8(n >> 8); U8(n); }
        void U32(int n) { U16(n >> 16); U16(n); }
        void Zero(int count) { for (int i = 0; i < count; i++) U8(0); }
        void Text(string text) => file.Write(Encoding.ASCII.GetBytes(text));
        void Set(int offset, int n) =>
            BinaryPrimitives.WriteInt32BigEndian(file.GetBuffer().AsSpan(offset), n);

        void Box(string type, Action write)
        {
            int start = (int)file.Position;
            U32(0);
            Text(type);
            write();
            Set(start, (int)file.Position - start);
        }

        void Full(string type, Action write, int flags = 0) =>
            Box(type, () => { U32(flags); write(); });

        void Matrix()
        {
            U32(0x10000); Zero(12);
            U32(0x10000); Zero(12);
            U32(0x40000000);
        }

        void Description(bool sound)
        {
            U32(1);
            Box(sound ? "mp4a" : "avc1", () =>
            {
                Zero(6); U16(1);
                if (!sound)
                {
                    Zero(16); U16(av.Width); U16(av.Height);
                    U32(0x480000); U32(0x480000); U32(0); U16(1);
                    Zero(32); U16(24); U16(65535);
                    Box("avcC", () => file.Write(av.Config));
                }
                else
                {
                    Zero(8); U16(channels); U16(16); Zero(4); U32(rate << 16);
                    Full("esds", () =>
                    {
                        var config = asc ?? throw new InvalidDataException();
                        // ES header (3), DecoderConfig (2 + 15 + ASC), SLConfig (3).
                        U8(3); U8(23 + config.Length); U16(2); U8(0);
                        U8(4); U8(15 + config.Length); U8(0x40); U8(0x15); // MPEG-4 Audio
                        Zero(3); U32(0); U32(0);
                        U8(5); U8(config.Length); file.Write(config);
                        U8(6); U8(1); U8(2); // predefined MP4 sync layer
                    });
                }
            });
        }

        int Track(bool sound)
        {
            var frames = sound ? audio : video;
            int count = sound ? audioCount : video.Count;
            int scale = sound ? rate : 1000;
            int ticks = sound ? count * 1024 : ms;
            int offset = 0;
            int delay = sound ? Delta(audio[0].Dts, video[0].Dts) : 0;
            int duration = sound ? Math.Min(ms - delay, (int)((long)ticks * 1000 / rate)) : ms;

            // Use unsigned composition offsets for decoders limited to ctts v0.
            // An edit removes the initial video reorder latency from the movie timeline.
            int shift = 0, start = 0;
            if (!sound)
            {
                start = int.MaxValue;
                foreach (var frame in video)
                {
                    shift = Math.Max(shift, -frame.Cts);
                    start = Math.Min(start, Delta(frame.Dts, video[0].Dts) + frame.Cts);
                }
                start += shift;
            }

            void Tables()
            {
                Full("stsd", () => Description(sound));
                Full("stts", () =>
                {
                    if (sound) { U32(1); U32(count); U32(1024); return; }
                    U32(count);
                    for (int i = 0; i < count; i++)
                    {
                        U32(1);
                        U32(i + 1 < count ? Delta(video[i + 1].Dts, video[i].Dts) :
                            ms - Delta(video[i].Dts, video[0].Dts));
                    }
                });
                if (!sound)
                {
                    if (video.Exists(x => x.Cts != 0))
                        Full("ctts", () =>
                        {
                            U32(count);
                            foreach (var frame in video) { U32(1); U32(frame.Cts + shift); }
                        });
                    Full("stss", () =>
                    {
                        int keys = 0;
                        foreach (var frame in video) if (frame.Key) keys++;
                        U32(keys);
                        for (int i = 0; i < count; i++) if (video[i].Key) U32(i + 1);
                    });
                }
                Full("stsc", () => { U32(1); U32(1); U32(count); U32(1); });
                Full("stsz", () =>
                {
                    U32(0); U32(count);
                    for (int i = 0; i < count; i++) U32(frames[i].Data.Length);
                });
                Full("stco", () => { U32(1); offset = (int)file.Position; U32(0); });
            }

            Box("trak", () =>
            {
                Full("tkhd", () =>
                {
                    Zero(8); U32(sound ? 2 : 1); U32(0); U32(delay + duration);
                    Zero(12); U16(sound ? 0x100 : 0); U16(0); Matrix();
                    U32(sound ? 0 : av.Width << 16); U32(sound ? 0 : av.Height << 16);
                }, 7);
                if (delay > 0 || start > 0)
                    Box("edts", () => Full("elst", () =>
                    {
                        U32(delay > 0 ? 2 : 1);
                        if (delay > 0) { U32(delay); U32(-1); U32(0x10000); }
                        U32(duration); U32(start); U32(0x10000);
                    }));
                Box("mdia", () =>
                {
                    Full("mdhd", () => { Zero(8); U32(scale); U32(ticks); U16(0x55c4); U16(0); });
                    Full("hdlr", () => { U32(0); Text(sound ? "soun" : "vide"); Zero(13); });
                    Box("minf", () =>
                    {
                        if (sound) Full("smhd", () => Zero(4));
                        else Full("vmhd", () => Zero(8), 1);
                        Box("dinf", () => Full("dref", () => { U32(1); Full("url ", () => { }, 1); }));
                        Box("stbl", Tables);
                    });
                });
            });
            return offset;
        }

        int videoOffset = 0, audioOffset = 0;
        Box("ftyp", () => { Text("isom"); U32(0x200); Text("isomiso2avc1mp41"); });
        Box("moov", () =>
        {
            Full("mvhd", () =>
            {
                Zero(8); U32(1000); U32(ms); U32(0x10000); U16(0x100);
                Zero(10); Matrix(); Zero(24); U32(3);
            });
            videoOffset = Track(false);
            if (audioCount != 0) audioOffset = Track(true);
        });
        Box("mdat", () =>
        {
            Set(videoOffset, (int)file.Position);
            foreach (var frame in video) file.Write(frame.Data);
            if (audioCount == 0) return;
            Set(audioOffset, (int)file.Position);
            for (int i = 0; i < audioCount; i++) file.Write(audio[i].Data);
        });
        return file.ToArray();
    }
}
