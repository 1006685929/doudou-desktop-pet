"""桌面窗口外观与提醒偏好；与宠物四项数值分开持久化。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from pet_stats import default_stats_path
from water_reminder import ReminderHours


MIN_PET_SIZE = 120
MAX_PET_SIZE = 480
DEFAULT_PET_SIZE = 240
DEFAULT_SKIN = "bulldog"
PET_SKINS = {"original": "原版豆豆", "bulldog": "蓝灰法斗"}
SOUND_MODES = {"all": "全部开启", "reminder": "仅提醒", "mute": "静音"}


class PetSettingsStore:
    """保存窗口尺寸和提醒开关，文件损坏时分别回退到默认值。"""

    def __init__(self, path: str | Path | None = None):
        self.path = Path(path) if path else default_stats_path().with_name("window_settings.json")

    def _load(self) -> dict[str, Any]:
        try:
            payload = json.loads(self.path.read_text(encoding="utf-8"))
            return payload if isinstance(payload, dict) else {}
        except (OSError, ValueError, TypeError, json.JSONDecodeError):
            return {}

    def _save_value(self, name: str, value: Any) -> bool:
        # 先读后写，调整尺寸时不会抹掉提醒开关，反之亦然。
        payload = self._load()
        payload[name] = value
        temporary = self.path.with_suffix(".tmp")
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
            temporary.replace(self.path)
            return True
        except OSError:
            return False

    def load_pet_size(self) -> int:
        value = self._load().get("pet_size", DEFAULT_PET_SIZE)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return DEFAULT_PET_SIZE
        return max(MIN_PET_SIZE, min(MAX_PET_SIZE, round(value)))

    def save_pet_size(self, size: int) -> bool:
        size = max(MIN_PET_SIZE, min(MAX_PET_SIZE, int(size)))
        return self._save_value("pet_size", size)

    def load_reminder_enabled(self) -> bool:
        value = self._load().get("reminder_enabled", True)
        return value if isinstance(value, bool) else True

    def save_reminder_enabled(self, enabled: bool) -> bool:
        return self._save_value("reminder_enabled", bool(enabled))


    def load_reminder_hours(self) -> ReminderHours:
        value = self._load().get("reminder_hours")
        if isinstance(value, dict):
            start, end, days = value.get("start"), value.get("end"), value.get("days")
            if (type(start) is int and type(end) is int and 0 <= start <= end <= 23
                    and isinstance(days, list) and days
                    and all(type(day) is int and 0 <= day <= 6 for day in days)):
                return ReminderHours(start, end, tuple(sorted(set(days))))
        return ReminderHours()

    def save_reminder_hours(self, hours: ReminderHours) -> bool:
        return self._save_value("reminder_hours", {
            "start": hours.start, "end": hours.end, "days": list(hours.days),
        })

    def load_sound_mode(self) -> str:
        value = self._load().get("sound_mode")
        return value if isinstance(value, str) and value in SOUND_MODES else "all"

    def save_sound_mode(self, mode: str) -> bool:
        return mode in SOUND_MODES and self._save_value("sound_mode", mode)

    def load_skin(self) -> str:
        value = self._load().get("skin")
        return value if isinstance(value, str) and value in PET_SKINS else DEFAULT_SKIN

    def save_skin(self, skin: str) -> bool:
        return skin in PET_SKINS and self._save_value("skin", skin)
