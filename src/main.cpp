#include "home.h"
#ifdef OF_LAUNCHER_TEST_HOOKS
#include "qa.h"
#endif

#include <commctrl.h>

using namespace of;

int WINAPI wWinMain(HINSTANCE instance, HINSTANCE, PWSTR command, int show) {
#ifdef OF_LAUNCHER_TEST_HOOKS
    const auto processStart = std::chrono::steady_clock::now();
#endif
    try {
        winrt::init_apartment(winrt::apartment_type::single_threaded);
        const auto args = SplitArguments(command);
        const bool scoped = args.size() == 2 && args[0] == L"--state-dir";
#ifdef OF_LAUNCHER_TEST_HOOKS
        if (!args.empty() && args[0].starts_with(L"--test-")) return qa::Run(args);
        const bool preview = args.size() >= 3 && args[0] == L"--render-preview";
        const bool benchmark = args.size() == 2 && args[0] == L"--benchmark-ui";
#else
        if (!args.empty() && !scoped) return 2;
        constexpr bool preview = false, benchmark = false;
#endif
        fs::path directory;
        Settings settings;
        winrt::handle lock;
        bool writable = true;
#ifdef OF_LAUNCHER_TEST_HOOKS
        if (preview && args[1] != L"-") settings = LoadSettings(fs::absolute(args[1]));
        if (!preview && !benchmark)
#endif
        {
            directory = scoped ? fs::absolute(args[1]) : StateFolder();
            fs::create_directories(directory);
            lock.attach(CreateFileW((directory / L"instances.lock").c_str(), GENERIC_WRITE, 0, nullptr,
                                    OPEN_ALWAYS, FILE_ATTRIBUTE_NORMAL, nullptr));
            if (!lock) throw Error(L"无法锁定配置。请确认同一配置目录只有一个启动器在使用。");
            try { settings = LoadSettings(directory / L"instances.json"); }
            catch (...) { writable = false; }
        }
        INITCOMMONCONTROLSEX controls{sizeof(controls), ICC_STANDARD_CLASSES | ICC_PROGRESS_CLASS};
        InitCommonControlsEx(&controls);
        Home home(std::move(directory), std::move(settings), writable, preview || benchmark);
        const auto dialog = home.Create(instance, preview && args.size() == 4 ? args[3] : L"");
#ifdef OF_LAUNCHER_TEST_HOOKS
        if (preview) {
            qa::Preview(dialog, fs::absolute(args[2]));
            DestroyWindow(dialog);
            return 0;
        }
#endif
        ShowWindow(dialog, benchmark ? SW_SHOWNOACTIVATE : show);
        UpdateWindow(dialog);
#ifdef OF_LAUNCHER_TEST_HOOKS
        if (benchmark) {
            qa::Benchmark(args[1], processStart);
            DestroyWindow(dialog);
            return 0;
        }
#endif

        ConfirmLauncherUpdate();
        return home.Run(!scoped);
    } catch (...) {
        MessageBoxW(nullptr, ExceptionMessage().c_str(), L"OF Launcher", MB_OK | MB_ICONWARNING);
        return 1;
    }
}
