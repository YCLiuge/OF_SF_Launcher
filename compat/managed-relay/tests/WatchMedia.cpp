// Local test only. Generate two seconds of changing luminance and silence,
// then decode the host's private playback URL with the native source reader.
#define NOMINMAX
#include <windows.h>
#include <mfapi.h>
#include <mfidl.h>
#include <mfreadwrite.h>
#include <wrl/client.h>
#include <cstdio>
#include <initializer_list>

using Microsoft::WRL::ComPtr;
#define OK(call) do { \
    HRESULT hr_ = (call); \
    if (FAILED(hr_)) { printf("%s failed %08X\n", #call, static_cast<unsigned>(hr_)); exit(1); } \
} while (0)

constexpr int W = 128, H = 96;

void format(IMFMediaType* type, bool video, bool output) {
    OK(type->SetGUID(MF_MT_MAJOR_TYPE, video ? MFMediaType_Video : MFMediaType_Audio));
    OK(type->SetGUID(MF_MT_SUBTYPE, video ? (output ? MFVideoFormat_H264 : MFVideoFormat_NV12):(output ? MFAudioFormat_AAC : MFAudioFormat_PCM)));
    if (video) {
        OK(MFSetAttributeSize(type, MF_MT_FRAME_SIZE, W, H));
        OK(MFSetAttributeRatio(type, MF_MT_FRAME_RATE, 25, 1));
        OK(MFSetAttributeRatio(type, MF_MT_PIXEL_ASPECT_RATIO, 1, 1));
        OK(type->SetUINT32(MF_MT_INTERLACE_MODE, MFVideoInterlace_Progressive));
        if (output) OK(type->SetUINT32(MF_MT_AVG_BITRATE, 300000));
    } else {
        OK(type->SetUINT32(MF_MT_AUDIO_NUM_CHANNELS, 2));
        OK(type->SetUINT32(MF_MT_AUDIO_BITS_PER_SAMPLE, 16));
        OK(type->SetUINT32(MF_MT_AUDIO_SAMPLES_PER_SECOND, 48000));
        OK(type->SetUINT32(MF_MT_AUDIO_AVG_BYTES_PER_SECOND, output ? 16000 : 192000));
        OK(type->SetUINT32(MF_MT_AUDIO_BLOCK_ALIGNMENT, output ? 1 : 4));
    }
}

void emit(const wchar_t* path, bool video, bool frag) {
    ComPtr<IMFSinkWriter> writer;
    ComPtr<IMFAttributes> at;
    OK(MFCreateAttributes(&at, 2));
    OK(at->SetUINT32(MF_SINK_WRITER_DISABLE_THROTTLING, TRUE));
    if (frag) OK(at->SetGUID(MF_TRANSCODE_CONTAINERTYPE, MFTranscodeContainerType_FMPEG4));
    OK(MFCreateSinkWriterFromURL(path, nullptr, at.Get(), &writer));
    ComPtr<IMFMediaType> input, output;
    OK(MFCreateMediaType(&input));
    OK(MFCreateMediaType(&output));
    format(input.Get(), video, false);
    format(output.Get(), video, true);
    DWORD stream;
    OK(writer->AddStream(output.Get(), &stream));
    OK(writer->SetInputMediaType(stream, input.Get(), nullptr));
    OK(writer->BeginWriting());
    for (int n = 0; n < 50; ++n) {
        ComPtr<IMFMediaBuffer> b;
        ComPtr<IMFSample> sample;
        OK(MFCreateSample(&sample));
        DWORD size = video ? W * H * 3 / 2 : 7680;
        OK(MFCreateMemoryBuffer(size, &b));
        BYTE* bytes;
        OK(b->Lock(&bytes, nullptr, nullptr));
        memset(bytes, video ? 128 : 0, size);
        if (video) memset(bytes, 20 + 4 * n, W * H);
        OK(b->Unlock());
        OK(b->SetCurrentLength(size));
        OK(sample->AddBuffer(b.Get()));
        OK(sample->SetSampleTime(n * 400000));
        OK(sample->SetSampleDuration(400000));
        OK(writer->WriteSample(stream, sample.Get()));
    }
    OK(writer->Finalize());
}

void check(const wchar_t* path) {
    for (bool video : {true, false}) {
        ComPtr<IMFSourceReader> reader;
        OK(MFCreateSourceReaderFromURL(path, nullptr, &reader));
        auto stream = video ? MF_SOURCE_READER_FIRST_VIDEO_STREAM : MF_SOURCE_READER_FIRST_AUDIO_STREAM;
        ComPtr<IMFMediaType> output;
        OK(MFCreateMediaType(&output));
        OK(output->SetGUID(MF_MT_MAJOR_TYPE, video ? MFMediaType_Video : MFMediaType_Audio));
        OK(output->SetGUID(MF_MT_SUBTYPE, video ? MFVideoFormat_NV12 : MFAudioFormat_PCM));
        OK(reader->SetCurrentMediaType(stream, nullptr, output.Get()));
        int count = 0;
        for (;;) {
            ComPtr<IMFSample> sample;
            DWORD flags;
            OK(reader->ReadSample(stream, 0, nullptr, &flags, nullptr, &sample));
            if (sample) ++count;
            if (flags & MF_SOURCE_READERF_ENDOFSTREAM) break;
        }
        printf("decoded %d %s frames\n", count, video ? "video":"audio");
        if (count < 40) exit(2);
    }
}

int wmain(int argc, wchar_t** argv) {
    OK(CoInitializeEx(nullptr, COINIT_MULTITHREADED));
    OK(MFStartup(MF_VERSION));
    if (argc > 1) check(argv[1]);
    else {
        emit(L"v.mp4", true, false);
        emit(L"a.mp4", false, false);
        emit(L"vf.mp4", true, true);
        emit(L"af.mp4", false, true);
    }
    MFShutdown();
    CoUninitialize();
}
