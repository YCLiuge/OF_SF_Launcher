#pragma once
#include "core.h"
#include <span>

namespace of {
HBITMAP DecodePicture(std::span<BYTE> bytes, SIZE target, SIZE limit);
HBITMAP LoadCover(HWND window);
void PaintCover(const DRAWITEMSTRUCT& item, HBITMAP bitmap);
}
