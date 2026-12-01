"""使用本地 SQLite 记录领养日期和每日互动。"""

from contextlib import closing
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
import sqlite3


XP_PER_LEVEL = 30
HANDSHAKE_LEVEL = 2
INTERACTIONS = {"pat": (1, 10), "feed": (3, 9)}


@dataclass(frozen=True)
class Growth:
    adopted: date
    today: date
    xp: int
    pets: int
    feeds: int
    milestones: tuple[tuple[str, str], ...] = ()

    @property
    def level(self) -> int:
        return self.xp // XP_PER_LEVEL + 1

    @property
    def age(self) -> str:
        days = max(0, (self.today - self.adopted).days)
        months, days_left = divmod(days, 7)
        years, months_left = divmod(months, 12)
        parts = []
        if years:
            parts.append(f"{years} 岁")
        if months_left:
            parts.append(f"{months_left} 个月")
        if days_left or not parts:
            parts.append(f"{days_left} 天")
        return " ".join(parts)

    @property
    def companion_day(self) -> int:
        return max(1, (self.today - self.adopted).days + 1)


@dataclass(frozen=True)
class JournalDay:
    day: date
    pets: int = 0
    feeds: int = 0
    xp: int = 0


@dataclass(frozen=True)
class GrowthJournal:
    days: tuple[JournalDay, ...]
    milestones: tuple[tuple[str, str], ...]


class GrowthStore:
    def __init__(self, path: Path):
        self.path = path
        self.last_error = ""
        today = date.today()
        self.growth = Growth(today, today, 0, 0, 0)
        self.refresh()

    def refresh(self) -> Growth:
        self._update()
        return self.growth

    def read_journal(self) -> GrowthJournal:
        today = date.today()
        with closing(sqlite3.connect(self.path, timeout=0.25)) as db, db:
            db.execute("BEGIN")
            db.execute("PRAGMA query_only = ON")
            adopted = db.execute("SELECT day FROM adoption WHERE id = 1").fetchone()[0]
            first_day = max(date.fromisoformat(adopted), today - timedelta(days=6))
            rows = db.execute(
                """SELECT day,
                          SUM(CASE WHEN action = 'pat' THEN count ELSE 0 END),
                          SUM(CASE WHEN action = 'feed' THEN count ELSE 0 END),
                          SUM(xp)
                   FROM interactions WHERE day BETWEEN ? AND ? GROUP BY day""",
                (first_day.isoformat(), today.isoformat()),
            )
            counts = {day: (pets, feeds, xp) for day, pets, feeds, xp in rows}
            days = []
            for offset in range((today - first_day).days + 1):
                day = today - timedelta(days=offset)
                days.append(JournalDay(day, *counts.get(day.isoformat(), (0, 0, 0))))
            milestones = [(adopted, "领养豆豆")]
            milestones.extend(self._first_interactions(db))
            for level, day in db.execute("SELECT level, day FROM reached_levels ORDER BY level"):
                milestones.append((day, f"升到 Lv. {level}"))
                if level == HANDSHAKE_LEVEL:
                    milestones.append((day, "解锁握手"))
        return GrowthJournal(tuple(days), tuple(sorted(milestones, key=lambda item: item[0], reverse=True)))

    @staticmethod
    def _first_interactions(db: sqlite3.Connection) -> list[tuple[str, str]]:
        labels = {"pat": "首次抚摸", "feed": "首次投喂"}
        return [
            (day, labels[action]) for action, day in db.execute(
                "SELECT action, MIN(day) FROM interactions GROUP BY action"
            ) if action in labels
        ]

    def record(self, action: str, *, earns_xp: bool = True) -> tuple[int, bool]:
        return self._update(action, earns_xp=earns_xp)

    def _update(self, action: str | None = None, *, earns_xp: bool = True) -> tuple[int, bool]:
        today = date.today()
        earned = 0
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with closing(sqlite3.connect(self.path, timeout=0.25)) as db, db:
                db.execute("""CREATE TABLE IF NOT EXISTS adoption (
                    id INTEGER PRIMARY KEY CHECK (id = 1), day TEXT NOT NULL
                )""")
                db.execute("""CREATE TABLE IF NOT EXISTS interactions (
                    day TEXT NOT NULL, action TEXT NOT NULL,
                    count INTEGER NOT NULL, xp INTEGER NOT NULL,
                    PRIMARY KEY (day, action)
                )""")
                db.execute("""CREATE TABLE IF NOT EXISTS reached_levels (
                    level INTEGER PRIMARY KEY, day TEXT NOT NULL
                )""")
                db.execute("INSERT OR IGNORE INTO adoption VALUES (1, ?)", (today.isoformat(),))
                adopted = date.fromisoformat(db.execute("SELECT day FROM adoption").fetchone()[0])
                if action is not None:
                    xp, cap = INTERACTIONS[action]
                    row = db.execute(
                        "SELECT xp FROM interactions WHERE day = ? AND action = ?",
                        (today.isoformat(), action),
                    ).fetchone()
                    if earns_xp:
                        earned = max(0, min(xp, cap - (row[0] if row else 0)))
                    db.execute(
                        """INSERT INTO interactions VALUES (?, ?, 1, ?)
                        ON CONFLICT(day, action) DO UPDATE SET count = count + 1, xp = xp + excluded.xp""",
                        (today.isoformat(), action, earned),
                    )
                totals = {
                    name: (count, xp)
                    for name, count, xp in db.execute(
                        "SELECT action, SUM(count), SUM(xp) FROM interactions GROUP BY action"
                    )
                }
                total_xp = sum(xp for _, xp in totals.values())
                level = total_xp // XP_PER_LEVEL + 1
                leveled_up = level > (total_xp - earned) // XP_PER_LEVEL + 1
                if leveled_up:
                    db.execute("INSERT OR IGNORE INTO reached_levels VALUES (?, ?)", (level, today.isoformat()))
                milestones = self._first_interactions(db)
                milestones.extend(
                    (day, f"升到 Lv. {reached}") for reached, day in
                    db.execute("SELECT level, day FROM reached_levels ORDER BY level DESC LIMIT 3")
                )
            self.growth = Growth(
                adopted, today, total_xp, totals.get("pat", (0, 0))[0],
                totals.get("feed", (0, 0))[0],
                tuple(sorted(milestones, key=lambda item: item[0], reverse=True)[:3]),
            )
            self.last_error = ""
            return earned, leveled_up
        except (OSError, sqlite3.Error, ValueError) as exc:
            self.last_error = str(exc)
            return 0, False
