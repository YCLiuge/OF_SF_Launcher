#include "registration.h"
#include "forms.h"
#include "pictures.h"
#include "registration_ids.h"
#include "resource.h"
#include "theme.h"

#include <commctrl.h>
#include <algorithm>
#include <atomic>
#include <chrono>
#include <memory>
#include <thread>

namespace of {
namespace {
using Clock = std::chrono::steady_clock;
enum class Stage { Unchecked, Available, Taken, Legacy, VerifyLookup, VerifyRegistration, Created };
enum class Action { Lookup, LookupImage, Register, RegisterImage };
constexpr UINT_PTR nameTimer = 1, resultTimer = 2, expiryTimer = 3;

struct Outcome {
    Stage stage = Stage::Unchecked;
    std::wstring message;
    Challenge challenge;
    std::wstring proof;
    Clock::time_point expires{};
};

Outcome WithImage(const Realm& realm, const std::wstring& username, bool lookup) {
    Outcome result{lookup ? Stage::VerifyLookup : Stage::VerifyRegistration,
                   lookup ? L"请输入图片验证码，检查账号是否可用。" : L"请完成区服验证码，再提交注册。"};
    result.challenge = RequestChallenge(realm, username, lookup ? L"lookup" : L"register");
    return result;
}

Outcome Execute(const Realm& realm, Action action, const Credentials& input) {
    if (action == Action::LookupImage || action == Action::RegisterImage) {
        return WithImage(realm, input.username, action == Action::LookupImage);
    }
    std::wstring error;
    if (action == Action::Lookup) {
        auto reply = LookupUsername(realm, input.username, input.challenge, input.answer);
        using Verdict = UsernameLookup::Verdict;
        switch (reply.verdict) {
        case Verdict::Available:
            return {Stage::Available, L"此账号可以注册。", {}, std::move(reply.proof),
                    Clock::now() + std::chrono::seconds(reply.validSeconds)};
        case Verdict::Taken: return {Stage::Taken, L"此账号已被使用，请换一个。"};
        case Verdict::Unsupported: return {Stage::Legacy, L"此区服会在提交注册时核对账号。"};
        case Verdict::Rejected: error = std::move(reply.error); break;
        }
    } else {
        const auto reply = Authenticate(realm, input, true);
        if (reply.code.empty()) return {Stage::Created};
        error = reply.code;
    }
    if (error == L"captcha_required" || error == L"captcha_invalid") {
        return WithImage(realm, input.username, action == Action::Lookup);
    }
    if (error == L"username_taken" || error == L"account_exists") {
        return {Stage::Taken, L"此账号已被使用，请换一个。"};
    }
    return {Stage::Unchecked, AccountErrorMessage(error)};
}

// A job owns all of its input and output. Closing a dialog drops its observer.
struct Pending {
    unsigned revision;
    Action action;
    Outcome result;
    std::atomic<bool> finished = false;
    Pending(unsigned version, Action operation) : revision(version), action(operation) {}
};

struct Form {
    const Realm& realm;
    Credentials& fields;
    std::wstring username;
    unsigned revision = 0;
    bool composing = false;
    bool lookupDue = false;
    Outcome current;
    std::shared_ptr<Pending> pending;
    HBITMAP bitmap = nullptr;
};

void ClearImage(HWND window, Form& form) {
    const auto previous = reinterpret_cast<HBITMAP>(
        SendDlgItemMessageW(window, ID_CAPTCHA, STM_SETIMAGE, IMAGE_BITMAP, 0));
    if (previous && previous != form.bitmap) DeleteObject(previous);
    if (form.bitmap) DeleteObject(form.bitmap);
    form.bitmap = nullptr;
}

void Layout(HWND window, bool captcha) {
    for (int id : {ID_REG_CAPTCHA_LABEL, ID_CAPTCHA, ID_CAPTCHA_REFRESH, ID_ANSWER}) {
        ShowWindow(GetDlgItem(window, id), captcha ? SW_SHOWNA : SW_HIDE);
    }
    RECT button{0, captcha ? 166 : 106, 0, captcha ? 197 : 137};
    MapDialogRect(window, &button);
    for (int id : {IDOK, IDCANCEL}) {
        const auto control = GetDlgItem(window, id);
        RECT rect{};
        GetWindowRect(control, &rect);
        MapWindowPoints(nullptr, window, reinterpret_cast<POINT*>(&rect), 2);
        SetWindowPos(control, nullptr, rect.left, button.top, 0, 0, SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE);
    }
    RECT frame{}, client{};
    GetWindowRect(window, &frame);
    GetClientRect(window, &client);
    SetWindowPos(window, nullptr, 0, 0, frame.right - frame.left, frame.bottom - frame.top - client.bottom + button.bottom,
                 SWP_NOMOVE | SWP_NOZORDER | SWP_NOACTIVATE);
}

void Buttons(HWND window, const Form& form) {
    const bool submitting = form.pending && form.pending->action == Action::Register;
    const bool verified = form.current.stage == Stage::Available || form.current.stage == Stage::Legacy ||
                          form.current.stage == Stage::VerifyRegistration;
    const bool hasAnswer = form.current.challenge.id.empty() || GetWindowTextLengthW(GetDlgItem(window, ID_ANSWER)) > 0;
    Put(window, IDOK, verified ? L"注册账号" : L"检查账号");
    EnableWindow(GetDlgItem(window, IDCANCEL), !submitting);
    EnableWindow(GetDlgItem(window, ID_USERNAME), !submitting);
    EnableWindow(GetDlgItem(window, ID_PASSWORD), !submitting);
    EnableWindow(GetDlgItem(window, ID_CAPTCHA_REFRESH), !form.pending);
    EnableWindow(GetDlgItem(window, IDOK), !form.pending && !form.composing && form.username.size() >= 3 &&
                 form.current.stage != Stage::Taken && hasAnswer &&
                 (!verified || GetWindowTextLengthW(GetDlgItem(window, ID_PASSWORD)) > 0));
}

void Run(HWND window, Form& form, Action action) {
    if (form.pending || form.composing || form.username.size() < 3) return;
    KillTimer(window, nameTimer);
    form.lookupDue = false;
    Credentials input;
    input.username = form.username;
    input.challenge = form.current.challenge.id;
    input.answer = Trim(Field(window, ID_ANSWER));
    if (action == Action::Register) {
        input.password = Field(window, ID_PASSWORD);
        input.accountProof = form.current.proof;
        if (input.password.empty()) return;
    }
    auto job = std::make_shared<Pending>(form.revision, action);
    std::thread([job, realm = form.realm, input = std::move(input)]() mutable {
        try {
            winrt::init_apartment();
            try { job->result = Execute(realm, job->action, input); }
            catch (...) { job->result.message = ExceptionMessage(); }
            winrt::uninit_apartment();
        } catch (...) { job->result.message = ExceptionMessage(); }
        SecureZeroMemory(input.password.data(), input.password.size() * sizeof(wchar_t));
        job->finished.store(true, std::memory_order_release);
    }).detach();
    form.pending = std::move(job);
    SetTimer(window, resultTimer, 45, nullptr);
    Put(window, ID_REG_FEEDBACK, action == Action::Register ? L"正在提交注册…" :
                                action == Action::Lookup ? L"正在核对账号…" : L"正在获取验证码…");
    Buttons(window, form);
}

void ScheduleLookup(HWND window, Form& form, bool now) {
    if (form.composing || form.username.size() < 3 || form.current.stage != Stage::Unchecked) return;
    KillTimer(window, nameTimer);
    if (!now) SetTimer(window, nameTimer, 500, nullptr);
    else {
        form.lookupDue = true;
        if (!form.pending) Run(window, form, Action::Lookup);
    }
}

void NameChanged(HWND window, Form& form) {
    const auto next = Trim(Field(window, ID_USERNAME));
    if (next == form.username) return;
    ++form.revision;
    form.username = next;
    form.current = {};
    form.lookupDue = false;
    KillTimer(window, expiryTimer);
    KillTimer(window, nameTimer);
    ClearImage(window, form);
    Layout(window, false);
    Put(window, ID_ANSWER, L"");
    Put(window, ID_REG_FEEDBACK, form.username.size() < 3 ? L"输入至少 3 个字符后自动检查。" : L"");
    Buttons(window, form);
    ScheduleLookup(window, form, false);
}

LRESULT CALLBACK UsernameEdit(HWND edit, UINT msg, WPARAM wp, LPARAM lp, UINT_PTR id, DWORD_PTR data) {
    auto& form = *reinterpret_cast<Form*>(data);
    const auto window = GetParent(edit);
    if (msg == WM_IME_STARTCOMPOSITION) {
        form.composing = true;
        KillTimer(window, nameTimer);
        Buttons(window, form);
    } else if (msg == WM_IME_ENDCOMPOSITION) {
        const auto result = DefSubclassProc(edit, msg, wp, lp);
        form.composing = false;
        NameChanged(window, form);
        Buttons(window, form);
        ScheduleLookup(window, form, false);
        return result;
    } else if (msg == WM_NCDESTROY) RemoveWindowSubclass(edit, UsernameEdit, id);
    return DefSubclassProc(edit, msg, wp, lp);
}

void Collect(HWND window, Form& form) {
    if (!form.pending || !form.pending->finished.load(std::memory_order_acquire)) return;
    auto job = std::move(form.pending);
    KillTimer(window, resultTimer);
    if (job->revision != form.revision) {
        Buttons(window, form);
        if (form.lookupDue) ScheduleLookup(window, form, true);
        return;
    }
    form.current = std::move(job->result);
    if (form.current.stage == Stage::Created) {
        form.fields.username = form.username;
        form.fields.password = Field(window, ID_PASSWORD);
        EndDialog(window, IDOK);
        return;
    }
    ClearImage(window, form);
    const bool captcha = !form.current.challenge.id.empty();
    Layout(window, captcha);
    Put(window, ID_ANSWER, L"");
    if (captcha) {
        RECT area{};
        GetClientRect(GetDlgItem(window, ID_CAPTCHA), &area);
        form.bitmap = DecodePicture(form.current.challenge.image, {area.right, area.bottom}, {1024, 256});
        SendDlgItemMessageW(window, ID_CAPTCHA, STM_SETIMAGE, IMAGE_BITMAP, reinterpret_cast<LPARAM>(form.bitmap));
        if (GetFocus() != GetDlgItem(window, ID_USERNAME) && GetFocus() != GetDlgItem(window, ID_PASSWORD)) {
            SetFocus(GetDlgItem(window, ID_ANSWER));
        }
    }
    if (form.current.stage == Stage::Available) {
        auto left = std::chrono::duration_cast<std::chrono::milliseconds>(form.current.expires - Clock::now()).count();
        SetTimer(window, expiryTimer, static_cast<UINT>(std::max(1LL, left)), nullptr);
    }
    Buttons(window, form);
    Put(window, ID_REG_FEEDBACK, form.current.message);
}

void SubmitForm(HWND window, Form& form) {
    if (form.pending || form.composing || form.current.stage == Stage::Taken) return;
    const auto stage = form.current.stage;
    if (stage == Stage::Available && Clock::now() >= form.current.expires) {
        form.current = {};
        Run(window, form, Action::Lookup);
    } else if (stage == Stage::Available || stage == Stage::Legacy || stage == Stage::VerifyRegistration) {
        Run(window, form, Action::Register);
    } else Run(window, form, Action::Lookup);
}

void CloseForm(HWND window, const Form& form) {
    if (form.pending && form.pending->action == Action::Register) {
        Put(window, ID_REG_FEEDBACK, L"注册请求已发送，正在等待区服确认…");
        return;
    }
    EndDialog(window, IDCANCEL);
}

INT_PTR CALLBACK RegisterDialog(HWND window, UINT message, WPARAM wp, LPARAM lp) {
    if (auto drawn = theme::ModalMessage(window, message, wp, lp)) return drawn;
    auto form = reinterpret_cast<Form*>(GetWindowLongPtrW(window, DWLP_USER));
    try {
        if (message == WM_INITDIALOG) {
            form = reinterpret_cast<Form*>(lp);
            SetWindowLongPtrW(window, DWLP_USER, lp);
            SetWindowSubclass(GetDlgItem(window, ID_USERNAME), UsernameEdit, 1, reinterpret_cast<DWORD_PTR>(form));
            Put(window, ID_REG_TARGET, form->realm.origin);
            SendDlgItemMessageW(window, ID_USERNAME, EM_LIMITTEXT, 40, 0);
            SendDlgItemMessageW(window, ID_PASSWORD, EM_LIMITTEXT, 128, 0);
            SendDlgItemMessageW(window, ID_ANSWER, EM_LIMITTEXT, 32, 0);
            Put(window, ID_USERNAME, form->fields.username);
            Put(window, ID_PASSWORD, form->fields.password);
            Layout(window, false);
            if (form->username.empty()) Put(window, ID_REG_FEEDBACK, L"输入至少 3 个字符后自动检查。");
            Buttons(window, *form);
            return TRUE;
        }
        if (!form) return FALSE;
        switch (message) {
        case WM_COMMAND: {
            const int id = LOWORD(wp), event = HIWORD(wp);
            if (id == IDCANCEL) CloseForm(window, *form);
            else if (id == ID_USERNAME && event == EN_CHANGE) NameChanged(window, *form);
            else if (id == ID_USERNAME && event == EN_KILLFOCUS) ScheduleLookup(window, *form, true);
            else if ((id == ID_PASSWORD || id == ID_ANSWER) && event == EN_CHANGE) Buttons(window, *form);
            else if (id == ID_CAPTCHA_REFRESH && event == BN_CLICKED) {
                Run(window, *form, form->current.stage == Stage::VerifyLookup ? Action::LookupImage : Action::RegisterImage);
            } else if (id == IDOK) SubmitForm(window, *form);
            else return FALSE;
            return TRUE;
        }
        case WM_TIMER:
            if (wp == nameTimer) { KillTimer(window, nameTimer); ScheduleLookup(window, *form, true); }
            else if (wp == resultTimer) Collect(window, *form);
            else if (wp == expiryTimer) {
                KillTimer(window, expiryTimer);
                if (!form->pending && form->current.stage == Stage::Available) {
                    form->current = {};
                    Buttons(window, *form);
                    Put(window, ID_REG_FEEDBACK, L"查重结果已过期，请重新检查。");
                }
            }
            return TRUE;
        case WM_CLOSE: CloseForm(window, *form); return TRUE;
        case WM_DESTROY: ClearImage(window, *form); return FALSE;
        }
    } catch (...) { Put(window, ID_REG_FEEDBACK, ExceptionMessage()); return TRUE; }
    return FALSE;
}
}

bool ShowRegistration(HWND owner, const Realm& realm, Credentials& fields) {
    Form form{realm, fields};
    const auto action = DialogBoxParamW(GetModuleHandleW(nullptr), MAKEINTRESOURCEW(IDD_REGISTRATION), owner,
                                        RegisterDialog, reinterpret_cast<LPARAM>(&form));
    if (action == -1) throw Error(L"无法打开注册窗口。");
    return action == IDOK;
}
}
