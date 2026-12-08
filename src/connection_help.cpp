#include "forms.h"
#include "resource.h"
#include "theme.h"

#include <array>

namespace of {
namespace {
struct Section { const wchar_t* title; const wchar_t* text; };
struct Topic { const wchar_t* label; std::array<Section, 3> sections; };

constexpr Topic topics[]{
    {L"加入区服", {{
        {L"粘贴完整邀请", L"把房主分享的 HTTPS 链接粘贴到首页。保留 #ofsf= 和后面的 64 位证书指纹。聊天中复制的 Markdown 链接也可以直接粘贴。"},
        {L"局域网地址", L"房主开放 HTTP 时，填写 http://192.168.1.20:18881。省略端口时 HTTP 使用 18881，HTTPS 使用 18443。启动器开的本地服请复制完整邀请。"},
        {L"登录这个区服", L"填写在该区服注册的账号和密码，选择游戏后点「登录并启动」。首次游玩可在首页点「注册账号」。"}
    }}},
    {L"选择游戏", {{
        {L"原生联机分支", L"在首页点「选择…」，选游戏 EXE。分支附有 of-launch.json 时，选这份文件可一并导入启动参数。"},
        {L"TapTap 和哔哩哔哩原版", L"使用完整便携包，选择已安装游戏的 launcher.exe 后即可登录。首次启动会准备联机缓存，后续启动沿用该缓存。"},
        {L"已有联机玩家包", L"仍可选择玩家包的 player-settings.json 或 Client 下的 launcher.exe。单独使用启动器 EXE 时，按「关联玩家包…」选择已有联机客户端。"}
    }}},
    {L"高级参数", {{
        {L"派发端口和游戏端口", L"沿用玩家包 player-ports.json 中的 http（派发）和 game（游戏）。默认值为 18881 和 11033。两项须不同，且与游戏的本机设置一致。"},
        {L"自定义证书", L"带指纹的邀请通常可直接使用。房主指定私有 CA 时，在「自定义证书」选择房主提供的证书文件。指纹不匹配时，请房主确认最新邀请。"},
        {L"运行时目录", L"分支要求自带 .NET 时，选择包含 dotnet.exe 的目录。已有可用运行环境时，这项可以留空。"}
    }}}
};

void ReadTopic(HWND window) {
    const auto index = SendDlgItemMessageW(window, ID_HELP_TOPIC, CB_GETCURSEL, 0, 0);
    if (index < 0 || index >= static_cast<LRESULT>(std::size(topics))) return;
    constexpr int titles[]{ID_HELP_HEAD1, ID_HELP_HEAD2, ID_HELP_HEAD3};
    constexpr int bodies[]{ID_HELP_TEXT1, ID_HELP_TEXT2, ID_HELP_TEXT3};
    const auto& sections = topics[index].sections;
    for (size_t i = 0; i < sections.size(); ++i) {
        SetDlgItemTextW(window, titles[i], sections[i].title);
        SetDlgItemTextW(window, bodies[i], sections[i].text);
    }
}

INT_PTR CALLBACK HelpDialog(HWND window, UINT message, WPARAM wp, LPARAM lp) {
    if (auto drawn = theme::ModalMessage(window, message, wp, lp)) return drawn;
    if (message == WM_INITDIALOG) {
        LOGFONTW font{};
        if (GetObjectW(reinterpret_cast<HFONT>(SendMessageW(window, WM_GETFONT, 0, 0)), sizeof(font), &font)) {
            font.lfWeight = FW_SEMIBOLD;
            font.lfHeight = MulDiv(font.lfHeight, 112, 100);
            const auto heading = CreateFontIndirectW(&font);
            if (heading) {
                SetWindowLongPtrW(window, DWLP_USER, reinterpret_cast<LONG_PTR>(heading));
                for (int id : {ID_HELP_HEAD1, ID_HELP_HEAD2, ID_HELP_HEAD3})
                    SendDlgItemMessageW(window, id, WM_SETFONT, reinterpret_cast<WPARAM>(heading), FALSE);
            }
        }
        for (const auto& topic : topics)
            SendDlgItemMessageW(window, ID_HELP_TOPIC, CB_ADDSTRING, 0, reinterpret_cast<LPARAM>(topic.label));
        SendDlgItemMessageW(window, ID_HELP_TOPIC, CB_SETCURSEL, static_cast<WPARAM>(lp), 0);
        ReadTopic(window);
        return TRUE;
    }
    if (message == WM_COMMAND) {
        if (LOWORD(wp) == ID_HELP_TOPIC && HIWORD(wp) == CBN_SELCHANGE) { ReadTopic(window); return TRUE; }
        if (LOWORD(wp) == IDOK || LOWORD(wp) == IDCANCEL) { EndDialog(window, LOWORD(wp)); return TRUE; }
    }
    if (message == WM_NCDESTROY)
        DeleteObject(reinterpret_cast<HFONT>(GetWindowLongPtrW(window, DWLP_USER)));
    return FALSE;
}
}

void ShowConnectionHelp(HWND owner, HelpTopic topic) {
    if (DialogBoxParamW(GetModuleHandleW(nullptr), MAKEINTRESOURCEW(IDD_CONNECTION_HELP), owner, HelpDialog,
                        static_cast<LPARAM>(topic)) == -1) throw Error(L"无法打开连接帮助。");
}
}
