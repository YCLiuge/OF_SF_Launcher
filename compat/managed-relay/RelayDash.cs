#nullable enable
using System;
using System.IO;
using System.Runtime.InteropServices;
using System.Threading;
using System.Threading.Tasks;

namespace Ofsf.ManagedMod;

// Native Windows Media Foundation, using compressed samples from local MP4
// files only. Neither a URL from a peer nor an executable path is accepted.
internal static class RelayDash
{
    private const uint FirstAudio = 0xfffffffd, FirstVideo = 0xfffffffc;
    private static readonly Guid Subtype = new("f7e34c9a-42e8-4714-b74b-cb29d72c35e5");
    private static readonly Guid H264 = new("34363248-0000-0010-8000-00aa00389b71");
    private static readonly Guid Aac = new("00001610-0000-0010-8000-00aa00389b71");

    internal static Task Remux(string video, string audio, string output, CancellationToken token) =>
        Task.Run(() =>
        {
            if (!Path.IsPathFullyQualified(output) || Path.GetFileName(output) != "movie.mp4" ||
                Path.GetFileName(video) != "video.mp4" || Path.GetFileName(audio) != "audio.mp4" ||
                Path.GetDirectoryName(video) != Path.GetDirectoryName(output) ||
                Path.GetDirectoryName(audio) != Path.GetDirectoryName(output) || File.Exists(output))
                throw new InvalidDataException();
            MFStartup(0x00020070, 0);
            ISinkWriter? sink = null;
            IAttributes? options = null;
            try
            {
                MFCreateAttributes(out options, 2);
                options.SetUINT32(new Guid("98d5b065-1374-4847-8d5d-31520fee7156"), 1); // disable converters
                options.SetUINT32(new Guid("08b845d8-2b74-4afe-9d53-be16d2d5ae4f"), 1); // disable throttling
                MFCreateSinkWriterFromURL(output, IntPtr.Zero, options, out sink);
                using var v = new Track(video, FirstVideo, H264, sink);
                using var a = new Track(audio, FirstAudio, Aac, sink);
                sink.BeginWriting();
                v.Read(token);
                a.Read(token);
                if (v.Done || a.Done) throw new InvalidDataException();
                while (!v.Done || !a.Done)
                {
                    token.ThrowIfCancellationRequested();
                    var track = a.Done || !v.Done && v.Timestamp <= a.Timestamp ? v : a;
                    sink.WriteSample(track.Output, track.Sample);
                    track.Read(token);
                }
                sink.Finish();
            }
            finally
            {
                if (sink != null) Marshal.ReleaseComObject(sink);
                if (options != null) Marshal.ReleaseComObject(options);
                MFShutdown();
            }
        }, token);

    private sealed class Track : IDisposable
    {
        private readonly ISourceReader reader;
        private readonly uint stream;
        internal readonly uint Output;
        internal long Timestamp;
        internal IntPtr Sample;
        internal bool Done => Sample == IntPtr.Zero;

        internal Track(string path, uint stream, Guid expected, ISinkWriter sink)
        {
            // Reject HTML, playlists and other non-ISO-BMFF responses before
            // passing the fixed local file name to the native source reader.
            using (var input = File.OpenRead(path))
            using (var reader = new BinaryReader(input))
            {
                input.Position = 4;
                if (reader.ReadUInt32() != 0x70797466) throw new InvalidDataException(); // ftyp
            }
            this.stream = stream;
            MFCreateSourceReaderFromURL(path, IntPtr.Zero, out reader);
            try
            {
                reader.SetStreamSelection(0xfffffffe, false);
                reader.SetStreamSelection(stream, true);
                reader.GetCurrentMediaType(stream, out var type);
                try
                {
                    type.GetGUID(Subtype, out var subtype);
                    if (subtype != expected) throw new InvalidDataException();
                    sink.AddStream(type, out Output);
                    sink.SetInputMediaType(Output, type, IntPtr.Zero);
                }
                finally { Marshal.ReleaseComObject(type); }
            }
            catch { Dispose(); throw; }
        }

        internal void Read(CancellationToken token)
        {
            if (!Done) { Marshal.Release(Sample); Sample = IntPtr.Zero; }
            for (int i = 0; i < 64; i++)
            {
                token.ThrowIfCancellationRequested();
                reader.ReadSample(stream, 0, out _, out uint flags, out Timestamp, out Sample);
                if ((flags & 0x31) != 0) throw new InvalidDataException(); // Error or format changed.
                if (!Done || (flags & 2) != 0) return;
            }
            throw new InvalidDataException();
        }

        public void Dispose()
        {
            if (!Done) Marshal.Release(Sample);
            Marshal.ReleaseComObject(reader);
        }
    }

    // Slots follow the Windows SDK mfreadwrite.h and mfobjects.h definitions.
    // Unused slots are declared solely to preserve the COM vtable offsets.
    [ComImport, Guid("70ae66f2-c809-4e4f-8915-bdcb406b7993"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    private interface ISourceReader
    {
        void GetStreamSelection();
        void SetStreamSelection(uint stream, bool selected);
        void GetNativeMediaType();
        void GetCurrentMediaType(uint stream, out IMediaType type);
        void SetCurrentMediaType();
        void SetCurrentPosition();
        void ReadSample(uint stream, uint control, out uint actual, out uint flags, out long timestamp, out IntPtr sample);
    }

    [ComImport, Guid("3137f1cd-fe5e-4805-a5d8-fb477448cb3d"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    private interface ISinkWriter
    {
        void AddStream(IMediaType type, out uint output);
        void SetInputMediaType(uint output, IMediaType input, IntPtr parameters);
        void BeginWriting();
        void WriteSample(uint output, IntPtr sample);
        void SendStreamTick();
        void PlaceMarker();
        void NotifyEndOfSegment();
        void Flush();
        void Finish();
    }

    [ComImport, Guid("44ae0fa8-ea31-4109-8d2e-4cae4997c555"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    private interface IMediaType
    {
        void GetItem(); void GetItemType(); void CompareItem(); void Compare();
        void GetUINT32(); void GetUINT64(); void GetDouble();
        void GetGUID(in Guid key, out Guid value);
    }

    [ComImport, Guid("2cd2d921-c447-44a7-a13c-4adabfc247e3"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    private interface IAttributes
    {
        void GetItem(); void GetItemType(); void CompareItem(); void Compare();
        void GetUINT32(); void GetUINT64(); void GetDouble(); void GetGUID();
        void GetStringLength(); void GetString(); void GetAllocatedString(); void GetBlobSize();
        void GetBlob(); void GetAllocatedBlob(); void GetUnknown(); void SetItem();
        void DeleteItem(); void DeleteAllItems();
        void SetUINT32(in Guid key, uint value);
    }

    [DefaultDllImportSearchPaths(DllImportSearchPath.System32)]
    [DllImport("mfplat.dll", ExactSpelling = true, PreserveSig = false)]
    private static extern void MFStartup(uint version, uint flags);
    [DefaultDllImportSearchPaths(DllImportSearchPath.System32)]
    [DllImport("mfplat.dll", ExactSpelling = true)]
    private static extern int MFShutdown();
    [DefaultDllImportSearchPaths(DllImportSearchPath.System32)]
    [DllImport("mfplat.dll", ExactSpelling = true, PreserveSig = false)]
    private static extern void MFCreateAttributes(out IAttributes attributes, uint capacity);
    [DefaultDllImportSearchPaths(DllImportSearchPath.System32)]
    [DllImport("mfreadwrite.dll", ExactSpelling = true, PreserveSig = false, CharSet = CharSet.Unicode)]
    private static extern void MFCreateSourceReaderFromURL(string path, IntPtr options, out ISourceReader reader);
    [DefaultDllImportSearchPaths(DllImportSearchPath.System32)]
    [DllImport("mfreadwrite.dll", ExactSpelling = true, PreserveSig = false, CharSet = CharSet.Unicode)]
    private static extern void MFCreateSinkWriterFromURL(string path, IntPtr stream, IAttributes options, out ISinkWriter sink);
}
