#pragma once

#include <windows.h>

namespace of::theme {
void Attach(HWND dialog);
INT_PTR ModalMessage(HWND dialog, UINT message, WPARAM wp, LPARAM lp);
void DrawAction(const DRAWITEMSTRUCT& item, bool hostPage);
void DrawHostCard(const DRAWITEMSTRUCT& item, bool running);
INT_PTR Colors(UINT message, HDC dc, HWND child);
}
