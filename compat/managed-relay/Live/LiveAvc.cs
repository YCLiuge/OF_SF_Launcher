#nullable enable
using System;
using System.Buffers.Binary;
using System.IO;

namespace Ofsf.ManagedMod;

// AVCDecoderConfigurationRecord and the geometry fields of its SPS (H.264 §7.3.2.1).
internal sealed class LiveAvc
{
    internal byte[] Config { get; }
    internal int Width { get; }
    internal int Height { get; }
    private readonly int lengthBytes;

    internal LiveAvc(ReadOnlySpan<byte> config)
    {
        if (config.Length is < 8 or > 65535 || config[0] != 1) throw new InvalidDataException();
        lengthBytes = (config[4] & 3) + 1;
        if (lengthBytes == 3) throw new InvalidDataException();
        var rest = config[6..];
        int spsCount = config[5] & 31;
        if (spsCount == 0) throw new InvalidDataException();
        for (int n = 0; n < spsCount; n++)
        {
            var (width, height) = Dimensions(ParameterSet(ref rest, 7));
            if (n != 0 && (Width != width || Height != height)) throw new InvalidDataException();
            Width = width;
            Height = height;
        }
        if (rest.IsEmpty || rest[0] == 0) throw new InvalidDataException();
        int ppsCount = rest[0];
        rest = rest[1..];
        for (int n = 0; n < ppsCount; n++) ParameterSet(ref rest, 8);
        Config = config.ToArray();
    }

    private static ReadOnlySpan<byte> ParameterSet(ref ReadOnlySpan<byte> rest, int type)
    {
        if (rest.Length < 3) throw new InvalidDataException();
        int length = BinaryPrimitives.ReadUInt16BigEndian(rest);
        if (length < 2 || length > rest.Length - 2 || (rest[2] & 0x9f) != type) throw new InvalidDataException();
        var payload = rest.Slice(3, length - 1);
        rest = rest[(length + 2)..];
        return payload;
    }

    // A container "keyframe" flag alone does not guarantee an independent decoder can start here.
    internal bool IsIdr(ReadOnlySpan<byte> sample)
    {
        bool idr = false, slice = false;
        while (!sample.IsEmpty)
        {
            if (sample.Length < lengthBytes) throw new InvalidDataException();
            uint size = 0;
            for (int i = 0; i < lengthBytes; i++) size = (size << 8) | sample[i];
            sample = sample[lengthBytes..];
            if (size == 0 || size > sample.Length || (sample[0] & 128) != 0) throw new InvalidDataException();
            int kind = sample[0] & 31;
            idr |= kind == 5;
            slice |= kind is >= 1 and <= 5;
            sample = sample[(int)size..];
        }
        if (!slice) throw new InvalidDataException();
        return idr;
    }

    private static (int, int) Dimensions(ReadOnlySpan<byte> escaped)
    {
        var rbsp = new byte[escaped.Length];
        int count = 0;
        for (int i = 0; i < escaped.Length; i++)
        {
            if (i >= 2 && escaped[i] == 3 && escaped[i - 1] == 0 && escaped[i - 2] == 0) continue;
            rbsp[count++] = escaped[i];
        }
        var bits = new Bits(rbsp.AsSpan(0, count));
        int profile = bits.Read(8);
        bits.Read(16); // constraints, level
        bits.Unsigned(); // seq_parameter_set_id
        int chroma = 1;
        if (profile is 100 or 110 or 122 or 244 or 44 or 83 or 86 or 118 or 128 or 138 or 139 or 134 or 135)
        {
            chroma = bits.Unsigned();
            if (chroma > 3) throw new InvalidDataException();
            bool separate = chroma == 3 && bits.Read(1) == 1;
            bits.Unsigned();
            bits.Unsigned();
            bits.Read(1);
            if (bits.Read(1) != 0)
            {
                for (int i = 0; i < (chroma == 3 ? 12 : 8); i++)
                {
                    if (bits.Read(1) == 0) continue;
                    int scale = 8;
                    for (int j = 0; j < (i < 6 ? 16 : 64) && scale != 0; j++)
                    {
                        int code = bits.Unsigned();
                        scale = (scale + ((code & 1) == 0 ? -code / 2 : (code + 1) / 2)) & 255;
                    }
                }
            }
            if (separate) chroma = 0;
        }
        bits.Unsigned(); // log2_max_frame_num_minus4
        int order = bits.Unsigned();
        if (order == 0) bits.Unsigned();
        else if (order == 1)
        {
            bits.Read(1);
            bits.Unsigned();
            bits.Unsigned();
            int offsets = bits.Unsigned();
            if (offsets > 255) throw new InvalidDataException();
            for (int i = 0; i < offsets; i++) bits.Unsigned();
        }
        else if (order != 2) throw new InvalidDataException();
        bits.Unsigned(); // max_num_ref_frames
        bits.Read(1);
        int width = (bits.Unsigned() + 1) * 16;
        int height = (bits.Unsigned() + 1) * 16;
        int factor = 2 - bits.Read(1);
        if (factor == 2) bits.Read(1);
        height *= factor;
        bits.Read(1);
        if (bits.Read(1) == 1)
        {
            width -= (bits.Unsigned() + bits.Unsigned()) * (chroma is 1 or 2 ? 2 : 1);
            height -= (bits.Unsigned() + bits.Unsigned()) * (chroma == 1 ? 2 : 1) * factor;
        }
        if (width is < 1 or > 4096 || height is < 1 or > 2304) throw new InvalidDataException();
        return (width, height);
    }

    private ref struct Bits
    {
        private readonly ReadOnlySpan<byte> bytes;
        private int pos;
        internal Bits(ReadOnlySpan<byte> bytes) { this.bytes = bytes; pos = 0; }

        internal int Read(int count)
        {
            if (pos + count > bytes.Length * 8) throw new InvalidDataException();
            int value = 0;
            while (count-- > 0)
            {
                value = (value << 1) | ((bytes[pos / 8] >> (7 - pos % 8)) & 1);
                pos++;
            }
            return value;
        }

        internal int Unsigned()
        {
            int zeros = 0;
            while (Read(1) == 0) if (++zeros > 16) throw new InvalidDataException();
            return (1 << zeros) - 1 + Read(zeros);
        }
    }
}
