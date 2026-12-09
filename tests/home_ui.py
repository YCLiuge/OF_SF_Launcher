"""Exercise the two native pages through the running launcher's Windows controls."""
import ctypes as c
from ctypes import wintypes as w
import subprocess
import time

user = c.WinDLL("user32", use_last_error=True)
enum_proc = c.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
user.EnumWindows.argtypes = [enum_proc, w.LPARAM]
user.GetWindowThreadProcessId.argtypes = [w.HWND, c.POINTER(w.DWORD)]
user.GetDlgItem.argtypes = [w.HWND, c.c_int]
user.GetDlgItem.restype = w.HWND
user.SendMessageW.argtypes = [w.HWND, w.UINT, w.WPARAM, w.LPARAM]
user.SendMessageW.restype = c.c_ssize_t
user.PostMessageW.argtypes = [w.HWND, w.UINT, w.WPARAM, w.LPARAM]
user.GetWindowLongW.argtypes = [w.HWND, c.c_int]
user.IsWindowEnabled.argtypes = [w.HWND]


def text(control):
    buf = c.create_unicode_buffer(4096)
    user.SendMessageW(control, 13, len(buf), c.addressof(buf))
    return buf.value


def put(control, value):
    buf = c.create_unicode_buffer(value)
    assert user.SendMessageW(control, 12, 0, c.addressof(buf))


def wait(check, detail, timeout=15):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = check()
        if value:
            return value
        time.sleep(.04)
    raise AssertionError(detail)


def window_for(pid, label):
    result = []
    @enum_proc
    def match(hwnd, _):
        owner = w.DWORD()
        user.GetWindowThreadProcessId(hwnd, c.byref(owner))
        if owner.value == pid and text(hwnd) == label:
            result.append(hwnd)
            return False
        return True
    user.EnumWindows(match, 0)
    return result[0] if result else None


def verify_home_forms(exe, temporary, invite):
    state = temporary / "界面验证"
    startup = subprocess.STARTUPINFO()
    startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    startup.wShowWindow = 0
    proc = subprocess.Popen([str(exe), "--state-dir", str(state)], startupinfo=startup)
    try:
        home = wait(lambda: window_for(proc.pid, "开放空间 · OF Launcher"), "启动器主窗口未就绪")
        field = lambda key: user.GetDlgItem(home, key)
        wait(lambda: user.IsWindowEnabled(field(223)), "客户端发现未完成")
        shown = lambda key: user.GetWindowLongW(field(key), -16) & 0x10000000
        click = lambda hwnd, key: user.PostMessageW(hwnd, 0x111, key, user.GetDlgItem(hwnd, key))
        assert all(shown(key) for key in (203, 220, 223, 400, 401, 402, 403))
        assert user.GetWindowLongW(field(401), -16) & 0x20  # ES_PASSWORD
        assert text(field(205)) == "尚未选择客户端"
        click(home, 223)
        wait(lambda: "区服地址" in text(field(219)), "空表单没有指向区服地址")
        put(field(203), f"\ufeff「[{invite}]　(<{invite}>)」。")
        user.SendMessageW(home, 0x111, (0x0200 << 16) | 203, field(203))
        assert text(field(203)) == invite, "从聊天复制的邀请未在首页整理成标准地址"
        click(home, 223)
        wait(lambda: "账号和密码" in text(field(219)), "导入未提示账号")
        put(field(400), "save_fixture")
        put(field(401), "synthetic save fixture password")
        click(home, 201)
        wait(lambda: shown(214) and not shown(401), "本地开服页面没有切换")
        assert text(field(230)).startswith("v") and shown(230)
        assert text(field(1)) in ("启动本地服", "选择服务端…")
        assert not field(225) and shown(227) and not shown(228)
        click(home, 227)
        options = wait(lambda: window_for(proc.pid, "开服设置"), "开服设置未打开")
        assert user.GetWindowLongW(user.GetDlgItem(options, 225), -16) & 0x20
        assert text(user.GetDlgItem(options, 213)) == "18443"
        click(options, 2)
        wait(lambda: not window_for(proc.pid, "开服设置"), "开服设置未关闭")
        click(home, 200)
        wait(lambda: shown(401) and not shown(214), "连接页面没有恢复")
        assert text(field(400)) == "save_fixture"
        click(home, 223)
        modal = wait(lambda: window_for(proc.pid, "导入个人存档"),
                     "未配置游戏的玩家无法从首页登录并打开存档")
        click(modal, 2)
        wait(lambda: not window_for(proc.pid, "导入个人存档"), "无法关闭存档窗口")
        put(field(203), "127.0.0.1:1")
        assert not text(field(400)) and not text(field(401)), "换区后仍有上一区服的凭据"
        user.PostMessageW(home, 0x10, 0, 0)
        assert proc.wait(timeout=10) == 0
        assert not (state / "instances.json").exists()
    finally:
        if proc.poll() is None:
            proc.terminate()
            proc.wait(timeout=5)
    return True
