"""Single place for the three supported PC channel differences.

The launcher ships this module to both ``client_tools`` and the bundled
``OverField-Server/app`` directory. Keeping the build-specific choices here
avoids scattered TapTap/BiliBili/Steam branches in prepare, launch, and dispatch.
"""
from typing import NamedTuple, Optional


class Channel(NamedTuple):
    key: str
    name: str
    build: str
    keep_official_data: bool
    login_url_mode: str
    steam: bool = False


TAPTAP = Channel("taptap-cn-1.1.12", "taptap", "2026-10-21-14-05-50", False, "tap")
BILIBILI = Channel("bilibili-cn-1.1.12", "bilibili", "2026-10-21-14-06-13", False, "empty_list")
STEAM = Channel("steam-global-26178963", "steam", "2026-10-24-12-00-58", True, "empty", True)
CHANNELS = (TAPTAP, BILIBILI, STEAM)

CHANNEL_INSPECT_NOTES = {
    "taptap": "支持原版登录与区服直连两种方式（默认原版登录，无需注入加载器）。",
    "bilibili": "支持区服直连模式进入区服（自动跳过 B 站启动器登录校验）。",
    "steam": "支持区服直连模式进入区服（自动跳过 Steam 登录校验并重定向资源地址）。",
}

DIRECT_LOGIN_REQUIRED_ERRORS = {
    "bilibili": "B 站客户端无法脱离原平台启动器完成登录校验，请在「设置 → 渠道登录方式」勾选「区服直连模式（免渠道登录）」后再进入游戏。",
    "steam": "Steam 客户端需通过内置直连组件重定向连接并跳过平台校验，请在「设置 → 渠道登录方式」勾选「区服直连模式（免渠道登录）」后再进入游戏。",
}


def for_build(build: Optional[str]) -> Optional[Channel]:
    if not isinstance(build, str):
        return None
    return next((channel for channel in CHANNELS if channel.build == build), None)


def for_id(channel_id: Optional[str]) -> Optional[Channel]:
    if not isinstance(channel_id, str):
        return None
    return next((channel for channel in CHANNELS if channel.key == channel_id), None)


def requires_direct_login(channel: Optional[Channel]) -> bool:
    return channel is not None and channel != TAPTAP
