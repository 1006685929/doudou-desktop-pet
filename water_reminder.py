"""整点喝水与休息提醒：时间调度、强制确认窗口和提醒控制。"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable

from PySide6.QtCore import QRect, Qt, QTimer, Signal
from PySide6.QtGui import QCloseEvent, QColor, QFont, QGuiApplication, QPalette
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from pet_stats import default_stats_path


REMINDER_START_HOUR = 9
REMINDER_END_HOUR = 18
REMINDER_TEXT = "主人，该喝水啦！\n起身活动一下，让眼睛和身体都休息一会儿。"


@dataclass(frozen=True)
class ReminderHours:
    start: int = REMINDER_START_HOUR
    end: int = REMINDER_END_HOUR
    days: tuple[int, ...] = (0, 1, 2, 3, 4, 5, 6)


class ReminderSchedule:
    """纯时间逻辑，与 Qt 分离，便于准确测试整点边界和去重。"""

    @staticmethod
    def slot_for(moment: datetime) -> str:
        return moment.strftime("%Y-%m-%dT%H:00")

    @classmethod
    def due_slot(
        cls,
        now: datetime,
        previous_check: datetime | None,
        last_acknowledged: str = "",
        hours: ReminderHours = ReminderHours(),
    ) -> str | None:
        """返回应提醒且尚未确认的整点；跨睡眠或计时不准时也能补提醒。

        只补当前小时内的提醒，不在下午启动时一次性追补当天所有整点。
        当前未确认的旧提醒由控制器继续保留，不会被新整点覆盖。
        """
        if now.weekday() not in hours.days or not hours.start <= now.hour <= hours.end:
            return None
        if previous_check is None:
            # 启动后只在整点的第一分钟内提醒，避免任意时间启动都立即弹窗。
            if now.minute != 0:
                return None
        else:
            current_hour = now.replace(minute=0, second=0, microsecond=0)
            previous_hour = previous_check.replace(minute=0, second=0, microsecond=0)
            if current_hour == previous_hour and previous_check.minute != 0:
                return None
            if current_hour < previous_hour and current_hour.date() == previous_check.date():
                return None
        slot = cls.slot_for(now)
        return None if slot == last_acknowledged else slot


class ReminderStore:
    """仅保存最后确认的整点，重启程序也不会在同一小时重复打扰。"""

    def __init__(self, path: str | Path | None = None):
        self.path = Path(path) if path else default_stats_path().with_name("reminders.json")

    def load_last_acknowledged(self) -> str:
        try:
            payload = json.loads(self.path.read_text(encoding="utf-8"))
            value = payload.get("last_acknowledged", "")
            return value if isinstance(value, str) else ""
        except (OSError, ValueError, TypeError, json.JSONDecodeError):
            return ""

    def save_last_acknowledged(self, slot: str) -> bool:
        temporary = self.path.with_suffix(".tmp")
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temporary.write_text(
                json.dumps({"last_acknowledged": slot}, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            temporary.replace(self.path)
            return True
        except OSError:
            return False


class WaterReminderDialog(QDialog):
    """不可通过 X、Esc、Alt+F4 或点击外部关闭的整点提醒窗口。"""

    confirmed = Signal(str)
    repeat_requested = Signal()
    snoozed = Signal(int)

    def __init__(self, slot: str, parent: QWidget | None = None):
        super().__init__(parent)
        self.slot = slot
        self._confirmed = False
        self.setWindowTitle("豆豆提醒你：喝水和休息")
        self.setFixedSize(440, 330)
        self.setWindowFlags(
            Qt.WindowType.Dialog
            | Qt.WindowType.CustomizeWindowHint
            | Qt.WindowType.WindowTitleHint
            | Qt.WindowType.WindowStaysOnTopHint
        )
        self.setWindowModality(Qt.WindowModality.ApplicationModal)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, False)

        palette = self.palette()
        palette.setColor(QPalette.ColorRole.Window, QColor("#FFF9EE"))
        self.setPalette(palette)
        self.setAutoFillBackground(True)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(30, 25, 30, 25)
        layout.setSpacing(14)

        title = QLabel("整点健康提醒")
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        title.setFont(QFont("Microsoft YaHei UI", 20, QFont.Weight.Bold))
        title.setStyleSheet("color: #7B4C2C;")
        layout.addWidget(title)

        message = QLabel(REMINDER_TEXT)
        message.setAlignment(Qt.AlignmentFlag.AlignCenter)
        message.setWordWrap(True)
        message.setFont(QFont("Microsoft YaHei UI", 12))
        message.setStyleSheet("color: #493A34; line-height: 1.5;")
        layout.addWidget(message, 1)

        self.waiting_label = QLabel("未确认前，豆豆会一直陪着你提醒哦")
        self.waiting_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.waiting_label.setStyleSheet("color: #A16B43;")
        layout.addWidget(self.waiting_label)

        self.confirm_button = QPushButton("我已喝水并休息")
        self.confirm_button.setMinimumHeight(48)
        self.confirm_button.setFont(QFont("Microsoft YaHei UI", 12, QFont.Weight.DemiBold))
        self.confirm_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.confirm_button.setStyleSheet(
            "QPushButton { background: #D9874F; color: white; border: none; border-radius: 10px; }"
            "QPushButton:hover { background: #C97540; }"
            "QPushButton:pressed { background: #B96535; }"
        )
        self.confirm_button.clicked.connect(self.confirm)
        layout.addWidget(self.confirm_button)
        snooze_row = QHBoxLayout()
        for minutes in (5, 10):
            button = QPushButton(f"延后 {minutes} 分钟")
            button.clicked.connect(lambda checked=False, delay=minutes: self.snoozed.emit(delay))
            snooze_row.addWidget(button)
        layout.addLayout(snooze_row)

        self.repeat_timer = QTimer(self)
        self.repeat_timer.setInterval(60_000)
        self.repeat_timer.timeout.connect(self.repeat_reminder)

    def show_reminder(self) -> None:
        """显示并抢占当前应用焦点；不影响其他程序的数据或操作。"""
        self._confirmed = False
        self._center_on_screen()
        self.show()
        self.raise_()
        self.activateWindow()
        self.confirm_button.setFocus()
        self.repeat_timer.start()

    def _center_on_screen(self) -> None:
        screen = QGuiApplication.screenAt(self.pos()) or QGuiApplication.primaryScreen()
        if screen is not None:
            area: QRect = screen.availableGeometry()
            self.move(area.center() - self.rect().center())

    def repeat_reminder(self) -> None:
        if self._confirmed or not self.isVisible():
            return
        # 持续置顶并再次请求狗叫，直到主人明确点击确认。
        self.show()
        self.raise_()
        self.activateWindow()
        self.repeat_requested.emit()

    def confirm(self) -> None:
        if self._confirmed:
            return
        self._confirmed = True
        self.repeat_timer.stop()
        self.confirmed.emit(self.slot)
        self.accept()

    def dismiss_without_confirmation(self) -> None:
        """供“关闭提醒功能”使用，不把本次弹窗记为已喝水确认。"""
        self._confirmed = True
        self.repeat_timer.stop()
        self.hide()

    def reject(self) -> None:
        """Esc 会调用 reject；未确认时直接忽略。"""
        if self._confirmed:
            super().reject()
        # 未确认时保持窗口，不调用父类关闭逻辑。

    def closeEvent(self, event: QCloseEvent) -> None:
        if self._confirmed:
            event.accept()
        else:
            event.ignore()
            self.show()
            self.raise_()

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_Escape and not self._confirmed:
            event.ignore()
            return
        super().keyPressEvent(event)


class WaterReminderController(QWidget):
    """每秒检查本地时间；同一时刻只维护一个不可取消的提醒。"""

    reminder_started = Signal(str)
    reminder_acknowledged = Signal(str)
    reminder_repeat = Signal()
    reminder_snoozed = Signal(int)

    def __init__(
        self,
        parent: QWidget | None = None,
        store: ReminderStore | None = None,
        now_provider: Callable[[], datetime] | None = None,
        dialog_factory: Callable[[str, QWidget | None], WaterReminderDialog] | None = None,
        hours: ReminderHours = ReminderHours(),
        defer_dialog: bool = False,
    ):
        super().__init__(parent)
        # 控制器不需要可见窗口，仅借用 QWidget 的生命周期和定时器。
        self.store = store or ReminderStore()
        self.now_provider = now_provider or datetime.now
        self.dialog_factory = dialog_factory or WaterReminderDialog
        self.last_acknowledged = self.store.load_last_acknowledged()
        self.previous_check: datetime | None = None
        self.current_slot: str | None = None
        self.dialog: WaterReminderDialog | None = None
        self.enabled = True
        self.hours = hours
        self.defer_dialog = defer_dialog
        self.snoozed: tuple[str, datetime] | None = None

        self.timer = QTimer(self)
        self.timer.setInterval(1000)
        self.timer.timeout.connect(self.check_now)
        self.timer.start()

    def set_enabled(self, enabled: bool) -> None:
        """开关整点调度；关闭功能可撤下当前弹窗，但不伪造喝水确认。"""
        self.enabled = bool(enabled)
        self.previous_check = None
        if self.enabled:
            self.timer.start()
            return
        self.timer.stop()
        if self.dialog is not None and self.dialog.isVisible():
            self.dialog.dismiss_without_confirmation()
        self.current_slot = None
        self.snoozed = None

    def check_now(self) -> None:
        if not self.enabled:
            return
        now = self.now_provider()
        previous = self.previous_check
        self.previous_check = now
        if self.current_slot is not None:
            return
        if self.snoozed is not None:
            slot, due = self.snoozed
            if now >= due:
                self.snoozed = None
                self.show_reminder(slot)
            return
        slot = ReminderSchedule.due_slot(now, previous, self.last_acknowledged, self.hours)
        if slot is not None:
            self.show_reminder(slot)

    def show_reminder(self, slot: str) -> None:
        """创建提醒；旧对话框只有已确认后才能走到这里。"""
        if self.dialog is not None:
            self.dialog.hide()
            self.dialog.deleteLater()
        self.current_slot = slot
        self.dialog = self.dialog_factory(slot, self.parentWidget() or self)
        self.dialog.confirmed.connect(self._on_confirmed)
        self.dialog.repeat_requested.connect(self.reminder_repeat)
        self.dialog.snoozed.connect(self._on_snoozed)
        if not self.defer_dialog:
            self.reveal_dialog()
        self.reminder_started.emit(slot)

    def reveal_dialog(self) -> bool:
        if self.current_slot is None or self.dialog is None or self.dialog.isVisible():
            return False
        self.dialog.show_reminder()
        return True

    def _on_snoozed(self, minutes: int) -> None:
        if self.current_slot is None or self.dialog is None:
            return
        self.snoozed = (self.current_slot, self.now_provider() + timedelta(minutes=minutes))
        self.current_slot = None
        self.dialog.dismiss_without_confirmation()
        self.reminder_snoozed.emit(minutes)

    def _on_confirmed(self, slot: str) -> None:
        self.last_acknowledged = slot
        self.store.save_last_acknowledged(slot)
        self.current_slot = None
        self.reminder_acknowledged.emit(slot)

    def shutdown(self) -> None:
        self.timer.stop()
        if self.dialog is not None:
            self.dialog.repeat_timer.stop()
