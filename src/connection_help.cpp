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
        {L"粘贴房主的邀请", L"在聊天里复制完整链接，点首页「区服地址或邀请」后按 Ctrl+V。如果链接带有 #ofsf=，请把后面的字符一起复制。形如 [文字](链接) 的内容也可以整段粘贴。"},
        {L"同一局域网的玩家", L"和房主连同一个 Wi-Fi 或路由器时，请房主点「复制邀请」发给你。房主开放 HTTP 时，按原样填写，例如 http://192.168.1.20:18881。只填 IP 默认按 HTTPS 连接。"},
        {L"填写该区服的账号", L"从未在这个区服注册时，先点「注册账号」。选好游戏后，在首页填写该区服的账号和密码，再点「登录并启动」。弹出验证码时，按图输入后继续。"}
    }}},
    {L"选择游戏", {{
        {L"已安装 TapTap 或哔哩哔哩原版", L"打开完整解压后的便携包，在首页点「选择…」，找到游戏安装目录里的 launcher.exe。首次连接可能要准备联机组件，进度会显示在首页底部。"},
        {L"房主发了联机玩家包", L"解压房主给的包，选择里面的 player-settings.json 或 Client 文件夹下的 launcher.exe。首页显示「关联玩家包…」时，点它选择其中一个文件。"},
        {L"房主发了社区分支", L"分支带有 of-launch.json 时，选择这份文件即可带入启动设置。只有 EXE 时，选择房主指定的游戏 EXE。游戏已打开时，请先退出再切换。"}
    }}},
    {L"证书与端口", {{
        {L"房主另发了 CA 证书", L"打开游戏「设置…」里的「高级设置」，在「区服 CA 证书」选择房主给的 .pem、.crt 或 .cer 文件。保存后用原来的 HTTPS 邀请。换服时按新房主说明清空或更换证书。"},
        {L"填写地址里的端口", L"地址中冒号后的数字就是端口，例如 192.168.1.20:18443。房主给了端口就一起粘贴。省略端口时，HTTPS 默认 18443，HTTP 默认 18881。"},
        {L"派发端口、游戏端口和运行时", L"高级设置里的派发和游戏端口供本机兼容组件使用，沿用玩家包的设置即可。只有分支说明要求另选 .NET 时，才填写包含 dotnet.exe 的目录。"}
    }}},
    {L"遇到问题", {{
        {L"提示地址格式有误", L"回到聊天里重新复制房主那条完整邀请。把首页旧地址全选并替换，只粘贴一条链接。遇到仍无法识别的内容，请房主直接发一份纯文本邀请。"},
        {L"提示证书有误或连接超时", L"证书提示出现时，请房主重发邀请或核对 CA 文件。连接超时时，确认地址含正确端口，并请房主确认服务是否已启动。如果是本地服，请核对是否在同一局域网。"},
        {L"游戏卡在读取联机配置", L"退出游戏后，用启动器重新启动一次。若仍卡住，把首页最后一条状态和游戏目录里 MelonLoader 文件夹中的 Latest.log 发给维护者。发送日志前请隐去账号和密码。"}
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
