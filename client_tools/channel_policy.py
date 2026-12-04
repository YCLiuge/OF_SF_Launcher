"""Single place for the supported CN 1.1.12 PC channel differences (TapTap and BiliBili).

The launcher ships this module to both ``client_tools`` and the bundled
``OverField-Server/app`` directory. Keeping the build-specific choices here
avoids scattered TapTap/BiliBili branches in prepare, launch, and dispatch.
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
CHANNELS = (TAPTAP, BILIBILI)

STEAM_BUILD = "2026-10-24-12-00-58"
UNSUPPORTED_CHANNEL_BUILDS = {
    STEAM_BUILD: "暂不支持 Steam 国际版（1.0.9，构建 2026-10-24-12-00-58，与国服 1.1.12 活动、卡池及配置表差异较大），请改用 TapTap 或 B 站国服 1.1.12 客户端。",
}

CHANNEL_INSPECT_NOTES = {
    "taptap": "默认启用 MelonLoader 区服直连模式，自动跳过已停服的官服渠道验证直接进服。",
    "bilibili": "默认启用 MelonLoader 区服直连模式，自动跳过官服与 B 站渠道验证直接进服。",
}

DIRECT_LOGIN_REQUIRED_ERRORS = {
    "taptap": "官服渠道验证已下线，请在「设置 → 渠道登录方式」勾选「启用区服直连模式（MelonLoader 免官服验证）」后再进入游戏。",
    "bilibili": "B 站与官服渠道验证已不可用，请在「设置 → 渠道登录方式」勾选「启用区服直连模式（MelonLoader 免官服验证）」后再进入游戏。",
}


def unsupported_build_reason(build: Optional[str]) -> Optional[str]:
    if not isinstance(build, str):
        return None
    return UNSUPPORTED_CHANNEL_BUILDS.get(build)


def for_build(build: Optional[str]) -> Optional[Channel]:
    if not isinstance(build, str):
        return None
    return next((channel for channel in CHANNELS if channel.build == build), None)


def for_id(channel_id: Optional[str]) -> Optional[Channel]:
    if not isinstance(channel_id, str):
        return None
    return next((channel for channel in CHANNELS if channel.key == channel_id), None)


def requires_direct_login(channel: Optional[Channel]) -> bool:
    return channel is not None
