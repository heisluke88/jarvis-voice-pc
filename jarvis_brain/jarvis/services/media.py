"""Windows global media playback control (Spotify, YouTube, Apple Music, browsers)."""

from __future__ import annotations

import ctypes
import sys
from typing import Any

# Windows Virtual-Key codes for system media keys
_VK_MEDIA = {
    "next": 0xB0,
    "previous": 0xB1,
    "stop": 0xB2,
    "play_pause": 0xB3,
    "play": 0xB3,
    "pause": 0xB3,
    "mute": 0xAD,
    "volume_down": 0xAE,
    "volume_up": 0xAF,
}


class MediaController:
    """Sends native Windows hardware media keys to control active audio/video players."""

    def __init__(self, dry_run: bool = False) -> None:
        self.dry_run = dry_run

    def media_control(self, action: str) -> dict[str, Any]:
        key_name = action.strip().lower()
        vk_code = _VK_MEDIA.get(key_name)
        if vk_code is None:
            return {
                "ok": False,
                "error": f"不支援的媒體動作：{action}。可用值：{', '.join(_VK_MEDIA)}",
            }

        if self.dry_run or sys.platform != "win32":
            return {"ok": True, "action": key_name, "simulated": True}

        # KEYEVENTF_EXTENDEDKEY = 0x0001, KEYEVENTF_KEYUP = 0x0002
        user32 = ctypes.windll.user32  # type: ignore[attr-defined]
        user32.keybd_event(vk_code, 0, 0x0001, 0)
        user32.keybd_event(vk_code, 0, 0x0001 | 0x0002, 0)
        return {"ok": True, "action": key_name}
