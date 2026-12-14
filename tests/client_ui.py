"""Drive client selection, settings and contextual help through the native Windows dialogs."""
import argparse
import ctypes as c
from ctypes import wintypes as w
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

from home_ui import enum_proc, put, text, user, wait

WM_COMMAND = 0x111
CB_GETCOUNT, CB_GETCURSEL, CB_SETCURSEL = 0x146, 0x147, 0x14E
CLIENTS, CONFIGURE, HELP, MORE, TOPIC = 205, 206, 231, 311, 320
user.GetClassNameW.argtypes = [w.HWND, w.LPWSTR, c.c_int]
user.GetWindowTextW.argtypes = [w.HWND, w.LPWSTR, c.c_int]
user.EnumChildWindows.argtypes = [w.HWND, enum_proc, w.LPARAM]
user.GetParent.argtypes = [w.HWND]
user.GetParent.restype = w.HWND
user.GetDlgCtrlID.argtypes = [w.HWND]
user.IsWindowEnabled.argtypes = [w.HWND]
user.IsWindowVisible.argtypes = [w.HWND]


def window_for(pid, title):
    # WM_GETTEXT can block on the launcher's IME helper windows. For another
    # process, GetWindowText reads the caption without messaging its UI thread.
    found = None
    caption = c.create_unicode_buffer(len(title) + 2)

    @enum_proc
    def match(hwnd, _):
        nonlocal found
        owner = w.DWORD()
        user.GetWindowThreadProcessId(hwnd, c.byref(owner))
        if owner.value == pid and user.GetWindowTextW(hwnd, caption, len(caption)) and caption.value == title:
            found = hwnd
            return False
        return True

    user.EnumWindows(match, 0)
    return found


def click(dialog, control):
    assert user.PostMessageW(dialog, WM_COMMAND, control, user.GetDlgItem(dialog, control))


def select(dialog, control, index):
    combo = user.GetDlgItem(dialog, control)
    assert user.SendMessageW(combo, CB_SETCURSEL, index, 0) == index
    assert user.PostMessageW(dialog, WM_COMMAND, control | (1 << 16), combo)


def filename_field(picker):
    """Explorer's FileNameControlHost contains the filename edit and its dropdown."""
    fields = []

    @enum_proc
    def collect(hwnd, _):
        cls = c.create_unicode_buffer(128)
        user.GetClassNameW(hwnd, cls, len(cls))
        if cls.value != "Edit":
            return True
        parent = hwnd
        while parent and parent != picker:
            user.GetClassNameW(parent, cls, len(cls))
            if cls.value == "FileNameControlHost" or user.GetDlgCtrlID(parent) in (0x047C, 0x0480):
                fields.append(hwnd)
                break
            parent = user.GetParent(parent)
        return True

    user.EnumChildWindows(picker, collect, 0)
    return fields[0] if len(fields) == 1 else None


def player_package(directory, stock, ports, realm=""):
    entry = directory / "Client" / "launcher.exe"
    entry.parent.mkdir(parents=True)
    entry.touch()
    (entry.parent / "version").write_text("2026-10-21-14-05-50", encoding="utf-8")
    kit = directory / "OverField-Server"
    (kit / "runtime-win64").mkdir(parents=True)
    (kit / "of.py").touch()
    (kit / "runtime-win64" / "python.exe").touch()
    dispatch, game = ports
    (directory / "player-ports.json").write_text(json.dumps({"http": dispatch, "game": game}), encoding="utf-8")
    source = {"source": str(stock.parent)}
    (entry.parent / ".of-private-client.json").write_text(json.dumps(source), encoding="utf-8")
    preset = directory / "player-settings.json"
    preset.write_text(json.dumps(source | {"home": str(directory), "publicTls": realm,
                                           "caFile": str(directory / "old-root.crt")}), encoding="utf-8")
    return preset, entry


def verify(exe, root, screenshots, installed_stock=None, mod_archive=None, mod_files=None):
    state = root / "设置"
    game = root / "开放空间" / "社区版"
    game.mkdir(parents=True)
    entry = game / "开放空间.exe"
    entry.touch()
    manifest = game / "of-launch.json"
    manifest.write_text(json.dumps({"schemaVersion": 1, "entry": entry.name, "mode": "ofsf",
                                    "name": "开放空间 · 社区版"}), encoding="utf-8")
    startup = subprocess.STARTUPINFO()
    startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    startup.wShowWindow = 4 if screenshots else 0
    env = os.environ | {"OF_LAUNCHER_UPDATE_FEED": str(root / "offline.json")}
    process = subprocess.Popen([exe, "--state-dir", state], env=env, startupinfo=startup)

    def dialog(title):
        return wait(lambda: window_for(process.pid, title), f"未打开「{title}」")

    def closed(title):
        wait(lambda: not window_for(process.pid, title), f"未关闭「{title}」")

    def shot(hwnd, name):
        if screenshots:
            from PIL import ImageGrab
            screenshots.mkdir(parents=True, exist_ok=True)
            ImageGrab.grab(window=hwnd).save(screenshots / (name + ".png"))

    def help_from(owner, expected, name):
        click(owner, HELP)
        form = dialog("连接帮助")
        topics = user.GetDlgItem(form, TOPIC)
        assert user.SendMessageW(topics, CB_GETCOUNT, 0, 0) == 6
        assert user.SendMessageW(topics, CB_GETCURSEL, 0, 0) == expected
        heading = user.GetDlgItem(form, 321)
        assert text(heading)
        shot(form, name)
        old = text(heading)
        select(form, TOPIC, 0 if expected == 1 else 1)
        wait(lambda: text(heading) != old, "切换主题后帮助正文没有更新")
        select(form, TOPIC, 3)
        wait(lambda: "地址格式" in text(heading), "切换到排错主题后没有显示地址提示")
        assert "启动日志" in text(user.GetDlgItem(form, 326))
        select(form, TOPIC, 4)
        wait(lambda: "检查资源数据" in text(user.GetDlgItem(form, 323)), "缺少资源检查排障说明")
        assert "复制日志" in text(user.GetDlgItem(form, 322))
        assert "交接" in text(user.GetDlgItem(form, 325))
        select(form, TOPIC, 5)
        wait(lambda: "OFChannelLogin.dll" in text(user.GetDlgItem(form, 322)), "缺少内置组件说明")
        assert "OFRetailRoute.dll" in text(user.GetDlgItem(form, 322))
        assert "UID" in text(user.GetDlgItem(form, 326))
        user.PostMessageW(form, 0x10, 0, 0)
        closed("连接帮助")

    picker_title = "选择原版 launcher.exe 或联机分支入口"
    link_title = "关联玩家包的 player-settings.json 或 Client 下的 launcher.exe"

    def file_dialog(title):
        picker = dialog(title)
        # The shell creates enabled controls before it finishes opening the
        # initial folder. WM_SETTEXT during that phase can hang the dialog.
        wait(lambda: user.IsWindowVisible(picker) and user.IsWindowEnabled(picker), f"文件选择框尚未显示「{title}」")
        return picker

    def pick(path, title=picker_title):
        if isinstance(path, (list, tuple)):
            path = " ".join(f'"{file.resolve(strict=True)}"' for file in path)
        else:
            path = str(path.resolve(strict=True))
            if title.startswith("选择 Mod"):
                path = f'"{path}"'
        picker = file_dialog(title)
        def ready_filename():
            field = filename_field(picker)
            return field if field and user.IsWindowEnabled(field) and user.IsWindowEnabled(user.GetDlgItem(picker, 1)) else None
        filename = wait(ready_filename, "未找到可用的系统文件名输入栏")
        put(filename, path)
        wait(lambda: text(filename) == path, "文件选择框未接收路径")
        click(picker, 1)
        closed(title)

    def cancel_picker(title=picker_title):
        click(file_dialog(title), 2)
        closed(title)

    try:
        home = dialog("开放空间 · OF Launcher")
        wait(lambda: user.IsWindowEnabled(user.GetDlgItem(home, CONFIGURE)), "客户端发现未完成")
        endpoint = user.GetDlgItem(home, 203)
        put(endpoint, "https://realm.example:18443")
        help_from(home, 0, "help-connect")
        assert text(endpoint) == "https://realm.example:18443"
        click(home, CONFIGURE)
        pick(manifest)
        combo = user.GetDlgItem(home, CLIENTS)
        wait(lambda: text(combo) == "开放空间 · 社区版", "选择清单后应直接回到首页")
        assert not window_for(process.pid, "游戏设置")
        shot(home, "connect")
        settings = state / "instances.json"
        before = settings.read_bytes()
        click(home, CONFIGURE)
        form = dialog("游戏设置")
        visible = lambda key: bool(user.GetWindowLongW(user.GetDlgItem(form, key), -16) & 0x10000000)
        assert visible(301) and visible(MORE) and visible(HELP)
        assert not any(visible(k) for k in (302, 303, 304, 305, 306, 307))
        shot(form, "client-settings")
        help_from(form, 1, "help-versions")
        put(user.GetDlgItem(form, 301), "临时名称")
        click(form, MORE)
        wait(lambda: visible(303) and visible(306), "高级设置未展开")
        help_from(form, 2, "help-advanced")
        assert visible(303) and text(user.GetDlgItem(form, 301)) == "临时名称"
        click(form, 2)
        closed("游戏设置")
        assert settings.read_bytes() == before and text(combo) == "开放空间 · 社区版"
        # The final option in this combobox is the Add action.
        select(home, CLIENTS, 1)
        cancel_picker()
        assert settings.read_bytes() == before and text(combo) == "开放空间 · 社区版"
        second = game / "另一分支.exe"
        second.touch()
        select(home, CLIENTS, 1)
        pick(second)
        wait(lambda: text(combo) == "另一分支", "选择 EXE 后应直接回到首页")
        assert not window_for(process.pid, "游戏设置")
        saved = json.loads(settings.read_bytes())
        entries = [Path(row["entry"]).resolve(strict=True) for row in saved["instances"]]
        assert entries == [entry.resolve(strict=True), second.resolve(strict=True)], entries
        stock = root / "TapTap" / "PC Games" / "176228"
        stock.mkdir(parents=True)
        raw = stock / "launcher.exe"
        raw.touch()
        (stock / "version").write_text("2026-10-21-14-05-50", encoding="utf-8")
        select(home, CLIENTS, 2)
        pick(raw)
        primary = user.GetDlgItem(home, 1)
        wait(lambda: user.IsWindowEnabled(home) and "关联玩家包" in text(primary),
             "选择原版后应直接回到首页，并显示关联玩家包")
        assert not window_for(process.pid, "选择游戏")
        pending_data = settings.read_bytes()
        pending = json.loads(pending_data)
        assert len(pending["instances"]) == 3
        pending_id = pending["selected"]
        row = next(row for row in pending["instances"] if row["id"] == pending_id)
        assert Path(row["entry"]).samefile(raw) and row["channel"] == "taptap"
        shot(home, "original-game")
        select(home, CLIENTS, 3)
        pick(raw)
        wait(lambda: user.IsWindowEnabled(home), "再次选择原版时重复弹窗")
        assert settings.read_bytes() == pending_data
        click(home, CONFIGURE)
        form = dialog("游戏设置")
        click(form, MORE)
        wait(lambda: bool(user.GetWindowLongW(user.GetDlgItem(form, 303), -16) & 0x10000000),
             "待关联游戏无法展开高级设置")
        put(user.GetDlgItem(form, 301), "取消本次修改")
        click(form, 2)
        closed("游戏设置")
        assert settings.read_bytes() == pending_data
        click(home, 1)
        cancel_picker(link_title)
        assert settings.read_bytes() == pending_data and "关联玩家包" in text(primary)
        assert not text(user.GetDlgItem(home, 400)) and not text(user.GetDlgItem(home, 401))
        wrong = root / "另一安装" / "launcher.exe"
        wrong.parent.mkdir()
        wrong.touch()
        mismatched, _ = player_package(root / "无关的玩家包", wrong, (44121, 44122))
        click(home, 1)
        pick(mismatched, link_title)
        wait(lambda: user.IsWindowEnabled(home), "不匹配的玩家包选择未完成")
        assert settings.read_bytes() == pending_data and "关联玩家包" in text(primary)
        preset, player_entry = player_package(root / "联机玩家包", raw, (44111, 44112), "https://old.example:41111")
        click(home, 1)
        pick(preset, link_title)
        wait(lambda: user.IsWindowEnabled(home) and text(primary) == "登录并启动", "关联后未恢复登录按钮")
        linked = json.loads(settings.read_bytes())
        assert linked["selected"] == pending_id and len(linked["instances"]) == 3
        imported = next(row for row in linked["instances"] if row["id"] == pending_id)
        assert Path(imported["entry"]).samefile(player_entry)
        assert (imported["channel"], imported["dispatchPort"], imported["gamePort"]) == ("taptap", 44111, 44112)
        assert text(endpoint) == "https://realm.example:18443" and not imported["certificate"]
        assert imported["realm"] != "https://old.example:41111"
        select(home, CLIENTS, 3)
        pick(raw)
        wait(lambda: user.IsWindowEnabled(home) and text(primary) == "登录并启动", "再次选择原游戏未识别既有关联")
        reused = json.loads(settings.read_bytes())
        assert reused["selected"] == pending_id and len(reused["instances"]) == 3
        user.PostMessageW(home, 0x10, 0, 0)
        assert process.wait(timeout=10) == 0

        # An explicit local package reference selects the game automatically.
        profiles = [(raw, json.dumps({"home": str(preset.parent)}).encode())]
        if installed_stock:
            pointer = Path(os.environ["LOCALAPPDATA"]) / "OverFieldLauncher" / "player-package.json"
            profiles.append((installed_stock.resolve(strict=True), pointer.read_bytes()))
        for i, (source, pointer) in enumerate(profiles):
            state = root / f"仅有玩家包指针{i}"
            state.mkdir()
            (state / "player-package.json").write_bytes(pointer)
            package_home = Path(json.loads(pointer)["home"])
            expected_entry = package_home / "Client" / "launcher.exe"
            ports = json.loads((package_home / "player-ports.json").read_bytes())
            process = subprocess.Popen([exe, "--state-dir", state], env=env, startupinfo=startup)
            home = dialog("开放空间 · OF Launcher")
            settings = state / "instances.json"
            wait(lambda: settings.is_file() and user.IsWindowEnabled(user.GetDlgItem(home, CONFIGURE))
                 and text(user.GetDlgItem(home, 1)) == "登录并启动",
                 "启动时没有自动找到已登记的玩家包")
            endpoint, primary = (user.GetDlgItem(home, key) for key in (203, 1))
            assert not window_for(process.pid, picker_title) and text(primary) == "登录并启动"
            linked = json.loads(settings.read_bytes())
            assert len(linked["instances"]) == 1
            imported = linked["instances"][0]
            assert Path(imported["entry"]).samefile(expected_entry) and Path(imported["sourceExe"]).samefile(source)
            assert (imported["dispatchPort"], imported["gamePort"]) == (ports["http"], ports["game"])
            assert not imported["certificate"] and not imported["realm"] and not text(endpoint)
            if i == 0:
                shot(home, "associated-game")
                put(endpoint, "https://my-realm.example:41112")
                select(home, CLIENTS, 1)
                pick(source)
                wait(lambda: user.IsWindowEnabled(home), "重选游戏未返回首页")
                assert json.loads(settings.read_bytes()) == linked
                assert text(endpoint) == "https://my-realm.example:41112"
                if mod_archive or mod_files:
                    mod_settings(home, expected_entry.parent, mod_archive, mod_files, dialog, closed, pick, shot)
            user.PostMessageW(home, 0x10, 0, 0)
            assert process.wait(timeout=10) == 0

        # Run the production layout with the two executables side by side.
        game_root = root / "原版根目录"
        game_root.mkdir()
        installed = game_root / "OFLauncher.exe"
        shutil.copyfile(exe, installed)
        shutil.copyfile(Path(os.environ["SystemRoot"]) / "System32/lz32.dll", game_root / "version.dll")
        for name in ("launcher.exe", "GameAssembly.dll", "UnityPlayer.dll"):
            (game_root / name).touch()
        (game_root / "launcher_Data").mkdir()
        (game_root / "version").write_text("2026-10-21-14-05-50", encoding="ascii")
        kit = game_root / "OverField-Server"
        (kit / "runtime-win64").mkdir(parents=True)
        (kit / "runtime-win64/python.exe").touch()
        (kit / "of.py").touch()
        (game_root / "stock-client").mkdir()
        (game_root / "stock-client/SOURCES.txt").touch()
        state = root / "引导设置"
        settings = state / "instances.json"
        process = subprocess.Popen([installed, "--state-dir", state], env=env, cwd=game_root, startupinfo=startup)
        home = dialog("开放空间 · OF Launcher")
        wait(settings.is_file, "原版根目录未识别")
        for before, after in ((0, 1), (1, 0)):
            click(home, CONFIGURE)
            form = dialog("游戏设置")
            guide = user.GetDlgItem(form, 328)
            assert text(guide) == "跳过界面新手引导" and user.SendMessageW(guide, 0xF0, 0, 0) == before
            if not before:
                shot(form, "stock-guides")
            user.SendMessageW(guide, 0xF1, after, 0)
            click(form, 1)
            closed("游戏设置")
            row = json.loads(settings.read_bytes())["instances"][0]
            assert Path(row["entry"]) == game_root / "launcher.exe" and row.get("hideGuides", False) == bool(after), row
        user.PostMessageW(home, 0x10, 0, 0)
        assert process.wait(timeout=10) == 0
    finally:
        if process.poll() is None:
            process.terminate()
            process.wait(timeout=5)


def mod_settings(home, client, archive, mod_files, dialog, closed, pick, shot):
    (client / "version.dll").touch()
    (client / "MelonLoader/net6").mkdir(parents=True)
    (client / "MelonLoader/net6/MelonLoader.dll").touch()
    (client / "Mods").mkdir()
    login = client / "Mods/OFChannelLogin.dll"
    login.write_bytes(b"login remains enabled")
    active = client / "Mods/mod.dll"
    parked = client / "Mods/mod.dll.oflauncher-disabled"
    private = client / "Mods/OverField.PrivateServer.dll"
    private_parked = Path(str(private) + ".oflauncher-disabled")
    settings_window = "游戏设置"
    picker = "选择 Mod DLL 或作者版 ZIP"

    def open_mod():
        wait(lambda: user.IsWindowEnabled(user.GetDlgItem(home, CONFIGURE)), "Mod 状态未更新")
        click(home, CONFIGURE)
        window = dialog(settings_window)
        checkbox = user.GetDlgItem(window, 317)
        assert user.IsWindowEnabled(checkbox)
        return window, checkbox

    form, checkbox = open_mod()
    assert user.SendMessageW(checkbox, 0x00F0, 0, 0) == 0
    shot(form, "mod-available")
    click(form, 319)
    pick(archive or mod_files / active.name, picker)
    wait(lambda: user.SendMessageW(checkbox, 0x00F0, 0, 0) == 1, "选择安装包后未勾选 Mod")
    click(form, 1)
    closed(settings_window)
    wait(active.is_file, "保存后未安装 Mod")
    payload = active.read_bytes()
    assert (client / "UserLibs/Chat.Client.dll").is_file() == bool(archive) and not parked.exists()

    if mod_files:
        form, checkbox = open_mod()
        assert text(user.GetDlgItem(form, 319)) == "替换文件…"
        click(form, 319)
        pick([mod_files / active.name, mod_files / private.name], picker)
        private_box = user.GetDlgItem(form, 327)
        wait(lambda: user.SendMessageW(private_box, 0x00F0, 0, 0) == 1, "导入私服插件后未勾选")
        shot(form, "mod-replacement")
        click(form, 1)
        closed(settings_window)
        wait(private.is_file, "保存后未安装私服插件")
        payload = (mod_files / active.name).read_bytes()
        assert active.read_bytes() == payload
        assert private.read_bytes() == (mod_files / private.name).read_bytes()
        form, checkbox = open_mod()
        user.SendMessageW(user.GetDlgItem(form, 327), 0x00F5, 0, 0)
        click(form, 1)
        closed(settings_window)
        wait(private_parked.is_file, "关闭私服插件后未停用")
        assert active.read_bytes() == payload and not private.exists()

    form, checkbox = open_mod()
    shot(form, "mod-enabled")
    user.SendMessageW(checkbox, 0x00F5, 0, 0)
    click(form, 2)
    closed(settings_window)
    assert active.read_bytes() == payload

    form, checkbox = open_mod()
    assert user.SendMessageW(checkbox, 0x00F0, 0, 0) == 1
    user.SendMessageW(checkbox, 0x00F5, 0, 0)
    click(form, 1)
    closed(settings_window)
    wait(parked.is_file, "取消勾选后 Mod 仍在加载目录")
    assert not active.exists() and login.read_bytes() == b"login remains enabled"

    form, checkbox = open_mod()
    assert user.SendMessageW(checkbox, 0x00F0, 0, 0) == 0
    user.SendMessageW(checkbox, 0x00F5, 0, 0)
    click(form, 1)
    closed(settings_window)
    wait(active.is_file, "重新勾选后未恢复已安装的 Mod")
    assert active.read_bytes() == payload and not parked.exists()


if __name__ == "__main__":
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("exe", type=Path)
    args.add_argument("--screenshots", type=Path)
    args.add_argument("--installed-stock", type=Path,
                      help="also discover an existing install using a temporary copy of its registered package pointer")
    args.add_argument("--mod-archive", type=Path, help="also install and toggle the pinned author ZIP in a fixture")
    args.add_argument("--mod-files", type=Path, help="verify imports and replacement using the local DLL pair")
    opts = args.parse_args()
    archive = opts.mod_archive.resolve(strict=True) if opts.mod_archive else None
    artifacts = Path(__file__).resolve().parents[1] / "artifacts"
    artifacts.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="of-client-ui-", dir=artifacts) as scratch:
        verify(opts.exe.resolve(strict=True), Path(scratch), opts.screenshots, opts.installed_stock, archive,
               opts.mod_files.resolve(strict=True) if opts.mod_files else None)
    print("Client UI: selection, discovery, settings, cancellation and help passed.")
