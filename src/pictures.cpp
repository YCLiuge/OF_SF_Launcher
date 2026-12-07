#include "pictures.h"
#include "resource.h"
#include <algorithm>
#include <wincodec.h>

namespace of {
HBITMAP DecodePicture(std::span<BYTE> bytes, SIZE target, SIZE limit) {
    auto factory = winrt::create_instance<IWICImagingFactory>(CLSID_WICImagingFactory);
    winrt::com_ptr<IWICStream> stream;
    winrt::check_hresult(factory->CreateStream(stream.put()));
    winrt::check_hresult(stream->InitializeFromMemory(bytes.data(), static_cast<DWORD>(bytes.size())));
    winrt::com_ptr<IWICBitmapDecoder> decoder;
    winrt::check_hresult(factory->CreateDecoderFromStream(stream.get(), nullptr, WICDecodeMetadataCacheOnDemand, decoder.put()));
    winrt::com_ptr<IWICBitmapFrameDecode> frame;
    winrt::check_hresult(decoder->GetFrame(0, frame.put()));
    UINT width = 0, height = 0;
    winrt::check_hresult(frame->GetSize(&width, &height));
    if (!width || !height || width > static_cast<UINT>(limit.cx) || height > static_cast<UINT>(limit.cy)) throw Error(L"图片尺寸无效。");
    winrt::com_ptr<IWICBitmapSource> image = frame.as<IWICBitmapSource>();
    if (width > static_cast<UINT>(target.cx) || height > static_cast<UINT>(target.cy)) {
        const auto factor = std::min(double(target.cx) / width, double(target.cy) / height);
        width = std::max(1u, static_cast<UINT>(width * factor));
        height = std::max(1u, static_cast<UINT>(height * factor));
        winrt::com_ptr<IWICBitmapScaler> scaler;
        winrt::check_hresult(factory->CreateBitmapScaler(scaler.put()));
        winrt::check_hresult(scaler->Initialize(image.get(), width, height, WICBitmapInterpolationModeFant));
        image = scaler.as<IWICBitmapSource>();
    }
    winrt::com_ptr<IWICFormatConverter> converter;
    winrt::check_hresult(factory->CreateFormatConverter(converter.put()));
    winrt::check_hresult(converter->Initialize(image.get(), GUID_WICPixelFormat32bppBGR, WICBitmapDitherTypeNone,
                                               nullptr, 0, WICBitmapPaletteTypeCustom));
    BITMAPINFO info{};
    info.bmiHeader.biSize = sizeof(info.bmiHeader);
    info.bmiHeader.biWidth = static_cast<LONG>(width);
    info.bmiHeader.biHeight = -static_cast<LONG>(height);
    info.bmiHeader.biPlanes = 1;
    info.bmiHeader.biBitCount = 32;
    void* pixels = nullptr;
    auto bitmap = CreateDIBSection(nullptr, &info, DIB_RGB_COLORS, &pixels, nullptr, 0);
    if (!bitmap) throw Error(L"无法显示图片。");
    const auto copied = converter->CopyPixels(nullptr, width * 4, width * height * 4, static_cast<BYTE*>(pixels));
    if (FAILED(copied)) { DeleteObject(bitmap); winrt::check_hresult(copied); }
    return bitmap;
}

HBITMAP LoadCover(HWND window) {
    const auto module = GetModuleHandleW(nullptr);
    const auto resource = FindResourceW(module, MAKEINTRESOURCEW(IDR_COVER), RT_RCDATA);
    auto data = static_cast<BYTE*>(LockResource(LoadResource(module, resource)));
    if (!data) return nullptr;
    RECT bounds{};
    GetClientRect(window, &bounds);
    const LONG edge = std::clamp(bounds.bottom * 4 / 3, 480L, 1600L);
    return DecodePicture({data, SizeofResource(module, resource)}, {edge, edge}, {1600, 1600});
}

void PaintCover(const DRAWITEMSTRUCT& item, HBITMAP bitmap) {
    const auto dc = item.hDC;
    const auto area = item.rcItem;
    const int width = area.right - area.left;
    const int height = area.bottom - area.top;
    BITMAP image{};
    if (!bitmap || !GetObjectW(bitmap, sizeof(image), &image) || width <= 0 || height <= 0) {
        FillRect(dc, &area, GetSysColorBrush(COLOR_WINDOW));
        return;
    }
    // The archived square cover contains white top and bottom margins.
    const int artHeight = MulDiv(image.bmHeight, 708, 1000);
    const int srcWidth = std::min<int>(image.bmWidth, MulDiv(artHeight, width, height));
    const int srcHeight = std::min(artHeight, MulDiv(image.bmWidth, height, width));
    const auto source = CreateCompatibleDC(dc);
    const auto old = SelectObject(source, bitmap);
    const auto state = SaveDC(dc);
    SetStretchBltMode(dc, HALFTONE);
    SetBrushOrgEx(dc, 0, 0, nullptr);
    StretchBlt(dc, area.left, area.top, width, height, source,
               (image.bmWidth - srcWidth) / 5, (image.bmHeight - srcHeight) / 2,
               srcWidth, srcHeight, SRCCOPY);
    RestoreDC(dc, state);
    SelectObject(source, old);
    DeleteDC(source);
}
}
