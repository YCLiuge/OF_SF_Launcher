// Native smoke-test helper only. Keep received clips in memory and decode each
// track with a fresh source reader. No URL, output file, or persistent cache.
#define NOMINMAX
#include <windows.h>
#include <shlwapi.h>
#include <mfapi.h>
#include <mfidl.h>
#include <mfreadwrite.h>
#include <wrl/client.h>
#include <algorithm>

using Microsoft::WRL::ComPtr;
#define REQUIRE(call) do { HRESULT result = (call); if (FAILED(result)) return result; } while (0)

static HRESULT Decode(const BYTE* data, UINT size, BOOL video, LONGLONG* stats)
{
    ComPtr<IStream> memory;
    memory.Attach(SHCreateMemStream(data, size));
    if (!memory) return E_OUTOFMEMORY;
    ComPtr<IMFByteStream> stream;
    REQUIRE(MFCreateMFByteStreamOnStreamEx(memory.Get(), &stream));
    ComPtr<IMFSourceReader> reader;
    REQUIRE(MFCreateSourceReaderFromByteStream(stream.Get(), nullptr, &reader));
    DWORD index = video ? MF_SOURCE_READER_FIRST_VIDEO_STREAM : MF_SOURCE_READER_FIRST_AUDIO_STREAM;
    REQUIRE(reader->SetStreamSelection(MF_SOURCE_READER_ALL_STREAMS, FALSE));
    REQUIRE(reader->SetStreamSelection(index, TRUE));
    ComPtr<IMFMediaType> output;
    REQUIRE(MFCreateMediaType(&output));
    REQUIRE(output->SetGUID(MF_MT_MAJOR_TYPE, video ? MFMediaType_Video : MFMediaType_Audio));
    REQUIRE(output->SetGUID(MF_MT_SUBTYPE, video ? MFVideoFormat_NV12 : MFAudioFormat_PCM));
    REQUIRE(reader->SetCurrentMediaType(index, nullptr, output.Get()));
    for (int i = 0; i < 4096; ++i)
    {
        ComPtr<IMFSample> sample;
        DWORD flags;
        LONGLONG timestamp;
        REQUIRE(reader->ReadSample(index, 0, nullptr, &flags, &timestamp, &sample));
        if (sample)
        {
            LONGLONG duration = 0;
            REQUIRE(sample->GetSampleDuration(&duration));
            if (!stats[0]) stats[1] = timestamp;
            else if (timestamp < stats[2]) ++stats[4];
            ++stats[0];
            stats[2] = timestamp;
            stats[3] = std::max(stats[3], timestamp + duration);
        }
        if (flags & MF_SOURCE_READERF_ENDOFSTREAM) return stats[0] ? S_OK : E_FAIL;
    }
    return E_FAIL;
}

extern "C" __declspec(dllexport) HRESULT ReadTrack(const BYTE* data, UINT size, BOOL video, LONGLONG* stats)
{
    REQUIRE(CoInitializeEx(nullptr, COINIT_MULTITHREADED));
    HRESULT hr = MFStartup(MF_VERSION);
    if (SUCCEEDED(hr))
    {
        hr = Decode(data, size, video, stats);
        MFShutdown();
    }
    CoUninitialize();
    return hr;
}
