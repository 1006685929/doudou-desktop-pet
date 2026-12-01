"""桌面小狗的四项数值及本地持久化。"""

from __future__ import annotations

import json
import os
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any


VALUE_MIN = 0.0
VALUE_MAX = 100.0
SATIETY_DECAY_PER_SECOND = 0.055
ENERGY_DECAY_PER_SECOND = 0.035
MOOD_DECAY_PER_SECOND = 0.012
SLEEP_ENERGY_RECOVERY_PER_SECOND = 0.35
OFFLINE_DECAY_CAP_SECONDS = 4 * 60 * 60


def clamp(value: float) -> float:
    return max(VALUE_MIN, min(VALUE_MAX, float(value)))


def default_stats_path() -> Path:
    """使用 Windows 用户应用数据目录，避免要求程序目录具有写权限。"""
    root = Path(os.environ.get("LOCALAPPDATA", str(Path.home())))
    return root / "DouDouPet" / "pet_stats.json"


@dataclass
class PetStats:
    affection: float = 45.0  # 好感度：记录主人与小狗的亲近程度
    satiety: float = 82.0   # 饱食度：低于阈值进入 Hungry
    energy: float = 86.0    # 精力值：活动时衰减，睡觉时恢复
    mood: float = 72.0      # 心情值：影响气泡与部分随机动画

    def normalize(self) -> None:
        self.affection = clamp(self.affection)
        self.satiety = clamp(self.satiety)
        self.energy = clamp(self.energy)
        self.mood = clamp(self.mood)

    def adjust(self, **changes: float) -> None:
        """按字段名增减数值，并始终限制在 0～100。"""
        for name, delta in changes.items():
            if name not in asdict(self):
                raise KeyError(f"未知数值字段：{name}")
            setattr(self, name, clamp(getattr(self, name) + delta))

    def update(self, seconds: float, sleeping: bool = False, active: bool = False) -> None:
        """按真实经过时间更新数值；离线衰减由 StatsStore 单独调用。"""
        seconds = max(0.0, min(seconds, 1.0))
        self.satiety = clamp(self.satiety - SATIETY_DECAY_PER_SECOND * seconds)
        if sleeping:
            self.energy = clamp(self.energy + SLEEP_ENERGY_RECOVERY_PER_SECOND * seconds)
        else:
            activity_factor = 1.45 if active else 1.0
            self.energy = clamp(self.energy - ENERGY_DECAY_PER_SECOND * activity_factor * seconds)
        hunger_factor = 2.0 if self.satiety < 25 else 1.0
        self.mood = clamp(self.mood - MOOD_DECAY_PER_SECOND * hunger_factor * seconds)

    def apply_offline_decay(self, seconds: float) -> None:
        """关闭程序后只做较弱的衰减，最多结算四小时，避免再次打开全是零。"""
        seconds = max(0.0, min(seconds, OFFLINE_DECAY_CAP_SECONDS))
        self.satiety = clamp(self.satiety - SATIETY_DECAY_PER_SECOND * 0.3 * seconds)
        self.energy = clamp(self.energy - ENERGY_DECAY_PER_SECOND * 0.2 * seconds)
        self.mood = clamp(self.mood - MOOD_DECAY_PER_SECOND * 0.25 * seconds)

    def to_dict(self) -> dict[str, float]:
        self.normalize()
        return {
            "affection": round(self.affection, 3),
            "satiety": round(self.satiety, 3),
            "energy": round(self.energy, 3),
            "mood": round(self.mood, 3),
        }


class StatsStore:
    """负责 JSON 读写；窗口和状态机不直接操作文件。"""

    def __init__(self, path: str | Path | None = None):
        self.path = Path(path) if path else default_stats_path()
        self.last_error = ""

    def load(self) -> PetStats:
        if not self.path.exists():
            return PetStats()
        try:
            payload = json.loads(self.path.read_text(encoding="utf-8"))
            stats = PetStats()
            for name in ("affection", "satiety", "energy", "mood"):
                value: Any = payload.get(name, getattr(stats, name))
                if isinstance(value, (int, float)) and not isinstance(value, bool):
                    setattr(stats, name, clamp(value))
            updated_at = float(payload.get("updated_at", time.time()))
            stats.apply_offline_decay(max(0.0, time.time() - updated_at))
            return stats
        except (OSError, ValueError, TypeError, json.JSONDecodeError) as exc:
            # 存档损坏时使用默认值，不让桌面宠物启动失败。
            self.last_error = str(exc)
            return PetStats()

    def save(self, stats: PetStats) -> bool:
        payload = stats.to_dict()
        payload["updated_at"] = time.time()
        temporary = self.path.with_suffix(".tmp")
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
            temporary.replace(self.path)
            self.last_error = ""
            return True
        except OSError as exc:
            self.last_error = str(exc)
            return False
