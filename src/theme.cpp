#include "theme.h"
#include "resource.h"

#include <commctrl.h>
#include <algorithm>
#include <string>
#include <cmath>
#include <vector>

namespace of::theme {
namespace {
struct Palette {
    COLORREF paper, field, ink, muted, line, hoverLine, accent, pressed, rail, selected, disabled, onAccent;
};

const Palette garden{
    RGB(248, 249, 245), RGB(255, 255, 253), RGB(32, 52, 43), RGB(81, 100, 89),
    RGB(201, 213, 200), RGB(128, 158, 138), RGB(37, 96, 73), RGB(24, 75, 55),
    RGB(230, 237, 227), RGB(250, 252, 247), RGB(235, 240, 233), RGB(255, 255, 255)
};
Palette palette = garden;

void ReadPalette() {
    HIGHCONTRASTW contrast{sizeof(contrast)};
    if (SystemParametersInfoW(SPI_GETHIGHCONTRAST, sizeof(contrast), &contrast, 0) &&
        (contrast.dwFlags & HCF_HIGHCONTRASTON)) {
        const auto background = GetSysColor(COLOR_WINDOW), foreground = GetSysColor(COLOR_WINDOWTEXT);
        const auto accent = GetSysColor(COLOR_HIGHLIGHT), highlightText = GetSysColor(COLOR_HIGHLIGHTTEXT);
        palette = {background, background, foreground, foreground, foreground, accent, accent, accent,
                   background, background, background, highlightText};
    } else palette = garden;
}

int Pixels(HWND window, int dip) {
    return MulDiv(dip, GetDpiForWindow(window), 96);
}

void Fill(HDC dc, const RECT& area, COLORREF color) {
    SetDCBrushColor(dc, color);
    FillRect(dc, &area, static_cast<HBRUSH>(GetStockObject(DC_BRUSH)));
}

DWORD DibColor(COLORREF color) {
    return RGB(GetBValue(color), GetGValue(color), GetRValue(color));
}

COLORREF Mix(COLORREF from, COLORREF to, double coverage) {
    const auto channel = [coverage](int a, int b) { return a + std::lround((b - a) * coverage); };
    return RGB(channel(GetRValue(from), GetRValue(to)), channel(GetGValue(from), GetGValue(to)),
               channel(GetBValue(from), GetBValue(to)));
}

// Rasterize only the curved corner samples. Straight edges and interiors are contiguous color runs.
void Bordered(HDC dc, RECT area, int radius, int stroke, COLORREF border, COLORREF face,
              COLORREF behind = palette.paper) {
    const int width = area.right - area.left, height = area.bottom - area.top;
    if (width <= 0 || height <= 0) return;
    radius = std::clamp(radius, 0, std::min(width, height) / 2);
    stroke = std::min(stroke, radius);
    thread_local std::vector<DWORD> pixels;
    pixels.resize(static_cast<size_t>(width) * height);
    const auto fill = DibColor(face), edge = DibColor(border);
    for (int y = 0; y < height; ++y) {
        auto row = pixels.data() + static_cast<size_t>(y) * width;
        const int side = std::min(y, height - y - 1);
        std::fill_n(row, width, side < stroke ? edge : fill);
        if (side >= radius) {
            std::fill_n(row, stroke, edge);
            std::fill_n(row + width - stroke, stroke, edge);
            continue;
        }
        const double dy = radius - side - 0.5;
        for (int x = 0; x < radius; ++x) {
            const double dx = radius - x - 0.5;
            const double inside = radius + 0.5 - std::sqrt(dx * dx + dy * dy);
            const auto outer = Mix(behind, border, std::clamp(inside, 0.0, 1.0));
            const auto color = stroke ? Mix(outer, face, std::clamp(inside - stroke, 0.0, 1.0)) : outer;
            row[x] = row[width - x - 1] = DibColor(color);
        }
    }
    BITMAPINFO info{};
    info.bmiHeader.biSize = sizeof(BITMAPINFOHEADER);
    info.bmiHeader.biWidth = width;
    info.bmiHeader.biHeight = -height;
    info.bmiHeader.biPlanes = 1;
    info.bmiHeader.biBitCount = 32;
    SetDIBitsToDevice(dc, area.left, area.top, width, height, 0, 0, 0, height, pixels.data(), &info, DIB_RGB_COLORS);
}

void Box(HDC dc, RECT area, int radius, COLORREF color, COLORREF behind = palette.paper) {
    Bordered(dc, area, radius, 0, color, color, behind);
}

std::wstring Caption(HWND control) {
    const auto length = GetWindowTextLengthW(control);
    std::wstring text(static_cast<size_t>(length) + 1, L'\0');
    text.resize(GetWindowTextW(control, text.data(), length + 1));
    return text;
}

void Label(HWND window, HDC dc, RECT area, COLORREF color, UINT flags) {
    const auto font = reinterpret_cast<HFONT>(SendMessageW(window, WM_GETFONT, 0, 0));
    if (font) SelectObject(dc, font);
    SetBkMode(dc, TRANSPARENT);
    SetTextColor(dc, color);
    const auto text = Caption(window);
    DrawTextW(dc, text.c_str(), static_cast<int>(text.size()), &area,
              flags | DT_VCENTER | DT_SINGLELINE | DT_END_ELLIPSIS | DT_NOPREFIX);
}

bool Hovered(HWND window) { return GetPropW(window, L"OF.Theme.Hover") != nullptr; }

void Refresh(HWND window) {
    RedrawWindow(window, nullptr, nullptr, RDW_INVALIDATE | RDW_FRAME);
}

void Hover(HWND window, UINT message) {
    if (message == WM_MOUSELEAVE || message == WM_NCMOUSELEAVE) {
        RemovePropW(window, L"OF.Theme.Hover");
        Refresh(window);
    } else {
        TRACKMOUSEEVENT track{sizeof(track), TME_LEAVE, window, 0};
        if (message == WM_NCMOUSEMOVE) track.dwFlags |= TME_NONCLIENT;
        TrackMouseEvent(&track);
        if (!Hovered(window)) {
            SetPropW(window, L"OF.Theme.Hover", reinterpret_cast<HANDLE>(1));
            Refresh(window);
        }
    }
}

void FieldFrame(HWND window, HDC dc, const RECT& area) {
    const bool active = IsWindowEnabled(window), focused = GetFocus() == window;
    const auto edge = !active ? palette.line : focused ? palette.accent :
                      Hovered(window) ? palette.hoverLine : palette.line;
    const auto face = active ? palette.field : palette.disabled;
    Fill(dc, area, palette.paper);
    Bordered(dc, area, Pixels(window, 9), focused ? std::max(2, Pixels(window, 1)) : 1, edge, face);
}

enum class Kind : DWORD_PTR { Edit, Combo, Check, Button, Progress, Push };

RECT Bounds(HWND control) {
    RECT area{};
    GetWindowRect(control, &area);
    OffsetRect(&area, -area.left, -area.top);
    return area;
}

RECT TextClient(HWND control) {
    RECT area{};
    GetClientRect(control, &area);
    POINT origin{};
    ClientToScreen(control, &origin);
    RECT window{};
    GetWindowRect(control, &window);
    OffsetRect(&area, origin.x - window.left, origin.y - window.top);
    return area;
}

void EditBorder(HWND window) {
    auto dc = GetWindowDC(window);
    if (!dc) return;
    auto saved = SaveDC(dc);
    const auto client = TextClient(window);
    ExcludeClipRect(dc, client.left, client.top, client.right, client.bottom);
    FieldFrame(window, dc, Bounds(window));
    RestoreDC(dc, saved);
    ReleaseDC(window, dc);
}

void EditInsets(HWND window, RECT& area) {
    auto dc = GetDC(window);
    auto font = reinterpret_cast<HFONT>(SendMessageW(window, WM_GETFONT, 0, 0));
    const auto previous = font && dc ? SelectObject(dc, font) : nullptr;
    TEXTMETRICW metrics{};
    if (dc) {
        GetTextMetricsW(dc, &metrics);
        if (previous) SelectObject(dc, previous);
        ReleaseDC(window, dc);
    }
    const int pad = std::min<int>(Pixels(window, 10), (area.right - area.left) / 4);
    const auto height = area.bottom - area.top;
    const auto line = std::max<LONG>(metrics.tmHeight + 1, Pixels(window, 14));
    area.left += pad;
    area.right -= pad;
    if (height > line) {
        area.top += (height - line) / 2;
        area.bottom = area.top + line;
    }
}

void Chevron(HWND window, HDC dc, int x, int y, bool check, COLORREF color) {
    const auto step = std::max(2, Pixels(window, 4));
    POINT chevron[]{{x - step, y - step / 2}, {x, y + step / 2}, {x + step, y - step / 2}};
    if (check) {
        chevron[0] = {x - step, y};
        chevron[1] = {x - step / 4, y + step * 2 / 3};
        chevron[2] = {x + step, y - step * 2 / 3};
    }
    const auto pen = CreatePen(PS_SOLID, std::max(1, Pixels(window, 2)), color);
    const auto old = SelectObject(dc, pen);
    Polyline(dc, chevron, 3);
    SelectObject(dc, old);
    DeleteObject(pen);
}

void DrawSurface(HWND window, HDC dc, Kind kind) {
    RECT area{};
    GetClientRect(window, &area);
    auto retained = SaveDC(dc);
    if (kind == Kind::Push) {
        const auto state = SendMessageW(window, BM_GETSTATE, 0, 0);
        DRAWITEMSTRUCT item{};
        item.CtlID = GetDlgCtrlID(window);
        item.hwndItem = window;
        item.hDC = dc;
        item.rcItem = area;
        if (state & BST_PUSHED) item.itemState |= ODS_SELECTED;
        if (state & BST_FOCUS) item.itemState |= ODS_FOCUS;
        if (SendMessageW(window, WM_QUERYUISTATE, 0, 0) & UISF_HIDEFOCUS) item.itemState |= ODS_NOFOCUSRECT;
        if (!IsWindowEnabled(window)) item.itemState |= ODS_DISABLED;
        DrawAction(item, false);
        RestoreDC(dc, retained);
        return;
    }
    const bool enabled = IsWindowEnabled(window);
    if (kind == Kind::Progress) {
        PBRANGE range{};
        SendMessageW(window, PBM_GETRANGE, FALSE, reinterpret_cast<LPARAM>(&range));
        const auto position = static_cast<int>(SendMessageW(window, PBM_GETPOS, 0, 0));
        const auto state = SendMessageW(window, PBM_GETSTATE, 0, 0);
        const auto color = state == PBST_ERROR ? RGB(155, 66, 53) :
                           state == PBST_PAUSED ? RGB(143, 99, 39) : palette.accent;
        const int radius = std::max(1L, area.bottom / 2);
        Fill(dc, area, palette.paper);
        Box(dc, area, radius, palette.rail);
        if (range.iHigh > range.iLow) {
            area.right = MulDiv(area.right, std::clamp(position, range.iLow, range.iHigh) - range.iLow,
                                range.iHigh - range.iLow);
            if (area.right) Box(dc, area, std::min<int>(radius, area.right / 2), color, palette.rail);
        }
        RestoreDC(dc, retained);
        return;
    }
    if (kind == Kind::Combo) {
        FieldFrame(window, dc, area);
        const auto iconX = area.right - Pixels(window, 16);
        Chevron(window, dc, iconX, area.bottom / 2, false, enabled ? palette.muted : palette.hoverLine);
        area.left += Pixels(window, 10);
        area.right = iconX - Pixels(window, 12);
    } else {
        Fill(dc, area, palette.paper);
        const auto size = Pixels(window, 15);
        const auto checked = SendMessageW(window, BM_GETCHECK, 0, 0) == BST_CHECKED;
        const auto top = (area.bottom - size) / 2;
        const RECT box{1, top, size + 1, top + size};
        const bool focus = GetFocus() == window;
        const auto edge = checked || focus ? palette.accent : Hovered(window) ? palette.hoverLine : palette.line;
        Bordered(dc, box, Pixels(window, 4), std::max(1, Pixels(window, focus ? 2 : 1)),
                 enabled ? edge : palette.line, checked ? palette.accent : enabled ? palette.field : palette.disabled);
        if (checked) Chevron(window, dc, box.left + size / 2, top + size / 2, true, palette.onAccent);
        area.left = size + Pixels(window, 8);
    }
    Label(window, dc, area, enabled ? palette.ink : palette.muted, DT_LEFT);
    RestoreDC(dc, retained);
}

LRESULT CALLBACK Surface(HWND window, UINT message, WPARAM wp, LPARAM lp,
                         UINT_PTR subclass, DWORD_PTR data) {
    const auto kind = static_cast<Kind>(data);
    switch (message) {
    case WM_NCCALCSIZE:
        if (kind == Kind::Edit) {
            // NCCALCSIZE_PARAMS starts with the proposed window rectangle in rgrc[0].
            auto& area = wp ? reinterpret_cast<NCCALCSIZE_PARAMS*>(lp)->rgrc[0] : *reinterpret_cast<RECT*>(lp);
            EditInsets(window, area);
            return 0;
        }
        break;
    case WM_NCPAINT:
        if (kind == Kind::Edit) { EditBorder(window); return 0; }
        break;
    case WM_NCHITTEST:
        if (kind == Kind::Edit) return HTCLIENT;
        break;
    case WM_MOUSEMOVE: case WM_NCMOUSEMOVE: case WM_MOUSELEAVE: case WM_NCMOUSELEAVE:
        Hover(window, message);
        break;
    case WM_PRINT: case WM_PRINTCLIENT:
        if (kind == Kind::Edit && message == WM_PRINT) {
            const auto dc = reinterpret_cast<HDC>(wp);
            const auto saved = SaveDC(dc);
            FieldFrame(window, dc, Bounds(window));
            const auto client = TextClient(window);
            IntersectClipRect(dc, client.left, client.top, client.right, client.bottom);
            OffsetViewportOrgEx(dc, client.left, client.top, nullptr);
            DefSubclassProc(window, WM_PRINTCLIENT, wp, lp);
            RestoreDC(dc, saved);
            return 0;
        }
        if (kind == Kind::Combo || kind == Kind::Check || kind == Kind::Progress || kind == Kind::Push) {
            DrawSurface(window, reinterpret_cast<HDC>(wp), kind);
            return 0;
        }
        break;
    case WM_PAINT:
        if (kind == Kind::Combo || kind == Kind::Check || kind == Kind::Progress || kind == Kind::Push) {
            PAINTSTRUCT paint{};
            const auto dc = BeginPaint(window, &paint);
            DrawSurface(window, dc, kind);
            EndPaint(window, &paint);
            return 0;
        }
        break;
    case WM_SETFOCUS: case WM_KILLFOCUS: case WM_ENABLE: case WM_SETTEXT:
    case CB_SETCURSEL: case CB_SHOWDROPDOWN: case BM_SETCHECK: case BM_SETSTYLE: case BM_SETSTATE:
    case PBM_SETRANGE32: case PBM_SETPOS: case PBM_SETSTATE:
        {
            const auto result = DefSubclassProc(window, message, wp, lp);
            Refresh(window);
            return result;
        }
    case WM_SETTINGCHANGE:
        ReadPalette();
        Refresh(window);
        break;
    case WM_NCDESTROY:
        RemovePropW(window, L"OF.Theme.Hover");
        RemoveWindowSubclass(window, Surface, subclass);
        break;
    }
    return DefSubclassProc(window, message, wp, lp);
}

void Skin(HWND window, Kind kind) {
    if (!window || !SetWindowSubclass(window, Surface, 1, static_cast<DWORD_PTR>(kind))) return;
    if (kind == Kind::Edit) {
        SetWindowLongPtrW(window, GWL_EXSTYLE, GetWindowLongPtrW(window, GWL_EXSTYLE) & ~WS_EX_CLIENTEDGE);
        SetWindowLongPtrW(window, GWL_STYLE, GetWindowLongPtrW(window, GWL_STYLE) & ~WS_BORDER);
        SendMessageW(window, EM_SETMARGINS, EC_LEFTMARGIN | EC_RIGHTMARGIN, 0);
        SetWindowPos(window, nullptr, 0, 0, 0, 0, SWP_NOSIZE | SWP_NOMOVE | SWP_NOACTIVATE | SWP_NOZORDER | SWP_FRAMECHANGED);
    } else if (kind == Kind::Combo) {
        const int id = GetDlgCtrlID(window);
        RECT desired{0, 0, 0, id == ID_LAN_ADDRESS || id == ID_CLIENTS ? 21L : 18L};
        MapDialogRect(GetParent(window), &desired);
        // A native combo sizes its selection field and drop-down list independently.
        SendMessageW(window, CB_SETITEMHEIGHT, static_cast<WPARAM>(-1),
                     std::max(1L, desired.bottom - 2 * GetSystemMetricsForDpi(SM_CYEDGE, GetDpiForWindow(window))));
    }
}
}

void Attach(HWND dialog) {
    ReadPalette();
    for (auto child = GetWindow(dialog, GW_CHILD); child; child = GetWindow(child, GW_HWNDNEXT)) {
        wchar_t name[32]{};
        GetClassNameW(child, name, ARRAYSIZE(name));
        const auto style = GetWindowLongPtrW(child, GWL_STYLE);
        if (!lstrcmpiW(name, L"Edit") && !(style & ES_MULTILINE)) Skin(child, Kind::Edit);
        else if (!lstrcmpiW(name, L"ComboBox") && (style & 3) == CBS_DROPDOWNLIST) Skin(child, Kind::Combo);
        else if (!lstrcmpiW(name, PROGRESS_CLASSW)) Skin(child, Kind::Progress);
        else if (!lstrcmpiW(name, L"Button")) {
            if ((style & BS_TYPEMASK) == BS_AUTOCHECKBOX) Skin(child, Kind::Check);
            if ((style & BS_TYPEMASK) == BS_OWNERDRAW) Skin(child, Kind::Button);
            if ((style & BS_TYPEMASK) == BS_PUSHBUTTON || (style & BS_TYPEMASK) == BS_DEFPUSHBUTTON)
                Skin(child, Kind::Push);
        }
    }
}

INT_PTR Colors(UINT message, HDC dc, HWND child) {
    DWORD_PTR type{};
    const bool edit = message == WM_CTLCOLOREDIT || (message == WM_CTLCOLORSTATIC && child &&
        GetWindowSubclass(child, Surface, 1, &type) && static_cast<Kind>(type) == Kind::Edit);
    const auto color = (edit || message == WM_CTLCOLORLISTBOX) ?
        (child && !IsWindowEnabled(child) ? palette.disabled : palette.field) : palette.paper;
    SetTextColor(dc, child && (!IsWindowEnabled(child) || GetDlgCtrlID(child) == ID_MOD_NOTE) ? palette.muted : palette.ink);
    SetBkColor(dc, color);
    SetDCBrushColor(dc, color);
    return reinterpret_cast<INT_PTR>(GetStockObject(DC_BRUSH));
}

INT_PTR ModalMessage(HWND dialog, UINT message, WPARAM wp, LPARAM lp) {
    if (message == WM_INITDIALOG) Attach(dialog);
    if (message >= WM_CTLCOLORMSGBOX && message <= WM_CTLCOLORSTATIC)
        return Colors(message, reinterpret_cast<HDC>(wp), reinterpret_cast<HWND>(lp));
    if (message == WM_DRAWITEM) {
        const auto& item = *reinterpret_cast<DRAWITEMSTRUCT*>(lp);
        if (item.CtlType == ODT_BUTTON) {
            DrawAction(item, false);
            return TRUE;
        }
    }
    return FALSE;
}

void DrawAction(const DRAWITEMSTRUCT& item, bool hostPage) {
    const auto window = item.hwndItem;
    const auto id = item.CtlID;
    const bool primary = id == IDOK || (GetWindowLongPtrW(window, GWL_STYLE) & BS_TYPEMASK) == BS_DEFPUSHBUTTON;
    const bool version = id == ID_VERSION;
    const bool link = id == ID_REGISTER || id == ID_HOST_SETTINGS || id == ID_HELP_LINK || id == ID_GAME_REPAIR || id == ID_LAUNCH_LOG ||
                      id == ID_CLIENT_MORE || id == ID_MOD_FILES || version;
    const bool updateNotice = version && Caption(window).find(L"有更新") != std::wstring::npos;
    const bool tab = id == ID_TAB_CONNECT || id == ID_TAB_HOST;
    const bool selected = id == static_cast<UINT>(hostPage ? ID_TAB_HOST : ID_TAB_CONNECT);
    const bool disabled = item.itemState & ODS_DISABLED, down = item.itemState & ODS_SELECTED;
    const bool focus = (item.itemState & (ODS_FOCUS | ODS_NOFOCUSRECT)) == ODS_FOCUS;
    const bool hot = Hovered(window);
    auto area = item.rcItem;
    const auto dc = item.hDC;
    const auto saved = SaveDC(dc);
    Fill(dc, area, palette.paper);
    const auto radius = Pixels(window, tab ? 11 : 9);
    if (tab) {
        const bool first = id == ID_TAB_CONNECT;
        Box(dc, area, radius, palette.rail);
        RECT seam = area;
        if (first) seam.left = (area.left + area.right) / 2;
        else seam.right = (area.left + area.right) / 2;
        Fill(dc, seam, palette.rail);
        InflateRect(&area, -Pixels(window, 3), -Pixels(window, 3));
        if (selected || hot || focus)
            Bordered(dc, area, Pixels(window, 8), 1, focus ? palette.accent : palette.line, palette.selected, palette.rail);
    } else if (updateNotice) {
        const auto font = reinterpret_cast<HFONT>(SendMessageW(window, WM_GETFONT, 0, 0));
        SelectObject(dc, font);
        RECT label{};
        const auto text = Caption(window);
        DrawTextW(dc, text.c_str(), -1, &label, DT_CALCRECT | DT_SINGLELINE);
        area.left = std::max(area.left, area.right - label.right - 2 * Pixels(window, 9));
        Bordered(dc, area, Pixels(window, 8), 1, palette.line, palette.rail);
        area.right -= Pixels(window, 9);
    } else if (!link) {
        const auto fill = disabled ? palette.disabled : primary ? (down || hot ? palette.pressed : palette.accent) :
                          (down || hot ? palette.rail : palette.field);
        Bordered(dc, area, radius, std::max(1, Pixels(window, focus ? 2 : 1)),
                 primary ? fill : focus ? palette.accent : hot ? palette.hoverLine : palette.line, fill);
        if (primary && focus) {
            RECT inner = area;
            InflateRect(&inner, -Pixels(window, 3), -Pixels(window, 3));
            Bordered(dc, inner, Pixels(window, 6), 1, palette.onAccent, fill, fill);
        }
    }
    auto foreground = disabled ? palette.muted : primary ? palette.onAccent :
                      link || selected ? palette.accent : palette.ink;
    if (version && !updateNotice) foreground = palette.muted;
    Label(window, dc, area, foreground, id == ID_CLIENT_MORE || id == ID_GAME_REPAIR || id == ID_LAUNCH_LOG ? DT_LEFT : link ? DT_RIGHT : DT_CENTER);
    if (link && (hot || focus)) {
        area.top = area.bottom - Pixels(window, 2);
        Fill(dc, area, foreground);
    }
    RestoreDC(dc, saved);
}

void DrawHostCard(const DRAWITEMSTRUCT& item, bool running) {
    const auto window = item.hwndItem;
    auto dc = item.hDC;
    const auto saved = SaveDC(dc);
    const auto rect = item.rcItem;
    const auto dip = [window](int value) { return Pixels(window, value); };
    const auto h = rect.bottom - rect.top;
    const auto paper = running ? palette.rail : palette.selected;
    Bordered(dc, rect, dip(15), 1, palette.line, paper);
    const int x = rect.left + dip(17), cy = rect.top + h / 2;
    const RECT tile{x, cy - dip(24), x + dip(48), cy + dip(24)};
    Box(dc, tile, dip(13), palette.accent, paper);
    for (int dy : {-9, 3}) {
        RECT unit{x + dip(12), cy + dip(dy), x + dip(36), cy + dip(dy + 8)};
        Bordered(dc, unit, dip(3), std::max(1, dip(1)), palette.onAccent, palette.accent, palette.accent);
        RECT led{unit.left + dip(4), unit.top + dip(3), unit.left + dip(7), unit.top + dip(5)};
        Fill(dc, led, palette.onAccent);
    }
    auto text = Caption(window);
    const auto split = text.find(L'\n');
    const auto title = text.substr(0, split);
    const auto detail = split == std::wstring::npos ? L"" : text.substr(split + 1);
    auto base = reinterpret_cast<HFONT>(SendMessageW(window, WM_GETFONT, 0, 0));
    LOGFONTW font{};
    GetObjectW(base, sizeof(font), &font);
    font.lfHeight = MulDiv(font.lfHeight, 138, 100);
    font.lfWeight = FW_SEMIBOLD;
    auto heading = CreateFontIndirectW(&font);
    SelectObject(dc, heading ? heading : base);
    SetBkMode(dc, TRANSPARENT);
    SetTextColor(dc, palette.ink);
    RECT line{tile.right + dip(16), cy - dip(29), rect.right - dip(12), cy + dip(4)};
    constexpr UINT flags = DT_LEFT | DT_VCENTER | DT_SINGLELINE | DT_NOPREFIX | DT_END_ELLIPSIS;
    DrawTextW(dc, title.c_str(), -1, &line, flags);
    SelectObject(dc, base);
    line.top = cy + dip(5);
    line.bottom = cy + dip(29);
    SetTextColor(dc, palette.muted);
    DrawTextW(dc, detail.c_str(), -1, &line, flags);
    RestoreDC(dc, saved);
    if (heading) DeleteObject(heading);
}
}
