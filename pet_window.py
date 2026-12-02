"""桌面窗口、鼠标手势、菜单、狗叫音效和状态展示。"""

from __future__ import annotations

import math
import random
import sqlite3
import sys
import time
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QObject, QPoint, QPointF, QRectF, Qt, QTimer, QUrl
from PySide6.QtGui import (
    QAction,
    QActionGroup,
    QBrush,
    QColor,
    QFont,
    QGuiApplication,
    QIcon,
    QMouseEvent,
    QPainter,
    QPen,
    QPixmap,
)
from PySide6.QtMultimedia import QSoundEffect
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QDialogButtonBox,
    QFormLayout,
    QGridLayout,
    QDialog,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QListWidget,
    QMenu,
    QProgressBar,
    QPushButton,
    QSpinBox,
    QSystemTrayIcon,
    QVBoxLayout,
    QWidget,
)

from dog_animation import DogAnimator
from pet_growth import HANDSHAKE_LEVEL, GrowthStore, XP_PER_LEVEL
from pet_settings import DEFAULT_SKIN, PET_SKINS, MAX_PET_SIZE, MIN_PET_SIZE, SOUND_MODES, PetSettingsStore
from pet_state_machine import IdleAction, PetState, PetStateMachine
from pet_stats import PetStats, StatsStore
from water_reminder import ReminderHours, ReminderStore, WaterReminderController


APP_NAME = "豆豆 - 交互桌面小狗"
WINDOW_SIZE = 240  # 绘制逻辑坐标；实际窗口可按比例缩放
# 犬吠录音：Freesound / Sadiquecat / Dog bark 2（CC0）。
BARK_SOUND = "assets/dog_bark.wav"
FEED_SOUND = "assets/dog_chew.wav"
WAKE_SOUND = "assets/dog_yawn.wav"
SLEEP_SOUND = "assets/dog_snore.wav"
LEVEL_SOUND = "assets/level_up.wav"


def resource_path(relative: str) -> Path:
    """同时支持源码目录和 PyInstaller 单文件解压目录。"""
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    return base / relative


def create_dog_icon(skin: str = DEFAULT_SKIN) -> QIcon:
    if skin == "bulldog":
        icon = QIcon(str(resource_path("assets/bulldog/icon.png")))
        if not icon.isNull():
            return icon
    pixmap = QPixmap(64, 64)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(QPen(QColor("#513B31"), 2.5))
    painter.setBrush(QBrush(QColor("#815236")))
    painter.drawEllipse(QRectF(2, 15, 19, 39))
    painter.drawEllipse(QRectF(43, 15, 19, 39))
    painter.setBrush(QBrush(QColor("#D9A05B")))
    painter.drawEllipse(QRectF(7, 7, 50, 51))
    painter.setBrush(QBrush(QColor("#FFF0D2")))
    painter.setPen(Qt.PenStyle.NoPen)
    painter.drawEllipse(QRectF(18, 32, 28, 23))
    painter.setBrush(QBrush(QColor("#40332F")))
    painter.drawEllipse(QRectF(18, 24, 6, 8))
    painter.drawEllipse(QRectF(40, 24, 6, 8))
    painter.drawRoundedRect(QRectF(26, 36, 12, 9), 4, 4)
    painter.end()
    return QIcon(pixmap)


def draw_fetch_ball(painter: QPainter, center: QPointF, radius: float) -> None:
    painter.setPen(QPen(QColor("#A34832"), radius * 0.13))
    painter.setBrush(QColor("#F47D59"))
    painter.drawEllipse(center, radius, radius)
    painter.setPen(QPen(QColor("#FFD1A9"), radius * 0.16, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    painter.drawArc(QRectF(center.x() - radius * .62, center.y() - radius * .62,
                           radius * 1.24, radius * 1.24), 65 * 16, 95 * 16)


class FetchBall(QWidget):
    def __init__(self, parent: QWidget):
        super().__init__(parent, Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint
                         | Qt.WindowType.WindowTransparentForInput | Qt.WindowType.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)

    def show_at(self, x: float, y: float) -> None:
        self.move(round(x - self.width() / 2), round(y - self.height() / 2))
        if not self.isVisible():
            self.show()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        draw_fetch_ball(painter, QPointF(self.width() / 2, self.height() / 2), self.width() * 0.40)
        painter.end()


@dataclass
class FetchGame:
    origin_x: float
    target_x: float
    ball_x: float
    ball_y: float
    direction: int
    elapsed: float = 0.0
    carrying: bool = False


class StatusDialog(QDialog):
    """查看四项实时数值；对话框打开期间主定时器仍会继续运行。"""

    LABELS = {
        "affection": "好感度",
        "satiety": "饱食度",
        "energy": "精力值",
        "mood": "心情值",
    }

    def __init__(self, pet: "PetWindow"):
        super().__init__(pet)
        self.pet = pet
        self.setWindowTitle("豆豆的状态")
        self.setMinimumWidth(300)
        layout = QVBoxLayout(self)
        growth = pet.growth_store.refresh()
        remaining = XP_PER_LEVEL - growth.xp % XP_PER_LEVEL
        layout.addWidget(QLabel(
            f"豆豆 · {growth.age} · Lv. {growth.level}\n"
            f"陪伴第 {growth.companion_day} 天 · 距升级 {remaining} 经验\n"
            f"累计抚摸 {growth.pets} 次 · 投喂 {growth.feeds} 次"
        ))
        if pet.growth_store.last_error:
            layout.addWidget(QLabel("暂时无法读取成长档案"))
        elif growth.milestones:
            history = "\n".join(f"{day}  {event}" for day, event in growth.milestones)
            layout.addWidget(QLabel(f"最近里程碑\n{history}"))
        self.state_label = QLabel()
        layout.addWidget(self.state_label)
        self.bars: dict[str, QProgressBar] = {}
        self.value_labels: dict[str, QLabel] = {}
        for name, label in self.LABELS.items():
            layout.addWidget(QLabel(label))
            row = QHBoxLayout()
            row.setSpacing(10)
            bar = QProgressBar()
            bar.setRange(0, 100)
            # 原生 QProgressBar 的内置数字在部分 Windows 字体/DPI 环境下会乱码。
            # 进度条只负责填充，数值交由独立的 QLabel 绘制。
            bar.setTextVisible(False)
            bar.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
            row.addWidget(bar, 1)
            self.bars[name] = bar

            value_label = QLabel()
            value_label.setFont(QFont("Segoe UI", 10))
            value_label.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
            value_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            value_label.setFixedWidth(
                max(76, value_label.fontMetrics().horizontalAdvance("100 / 100") + 12)
            )
            row.addWidget(value_label)
            self.value_labels[name] = value_label
            layout.addLayout(row)
        self.hint_label = QLabel()
        self.hint_label.setWordWrap(True)
        layout.addWidget(self.hint_label)
        journal_button = QPushButton("成长日记")
        journal_button.clicked.connect(self.open_journal)
        layout.addWidget(journal_button)
        close_button = QPushButton("知道啦")
        close_button.clicked.connect(self.accept)
        layout.addWidget(close_button)
        self.refresh()

    def open_journal(self):
        dialog = QDialog(self)
        dialog.setWindowTitle("豆豆的成长日记")
        layout = QVBoxLayout(dialog)
        try:
            journal = self.pet.growth_store.read_journal()
        except (sqlite3.Error, ValueError):
            layout.addWidget(QLabel("暂时无法读取成长日记"))
        else:
            layout.addWidget(QLabel("最近 7 天"))
            daily = QGridLayout()
            for column, heading in enumerate(("日期", "抚摸", "投喂", "经验")):
                daily.addWidget(QLabel(heading), 0, column)
            for row, entry in enumerate(journal.days, start=1):
                day = entry.day.strftime("%m-%d")
                for column, value in enumerate((day, entry.pets, entry.feeds, f"+{entry.xp}")):
                    daily.addWidget(QLabel(str(value)), row, column)
            layout.addLayout(daily)
            layout.addWidget(QLabel("成长里程碑"))
            milestones = QListWidget(dialog)
            milestones.addItems([f"{day}  {event}" for day, event in journal.milestones])
            milestones.setFixedHeight(105)
            layout.addWidget(milestones)
        close_button = QPushButton("关闭", dialog)
        close_button.clicked.connect(dialog.close)
        layout.addWidget(close_button)
        self.pet._place_dialog_near_pet(dialog)
        dialog.exec()
        dialog.deleteLater()

    def refresh(self):
        self.state_label.setText(f"当前状态：{self.pet.machine.state.value}")
        for name, bar in self.bars.items():
            value = round(getattr(self.pet.stats, name))
            bar.setValue(value)
            self.value_labels[name].setText(f"{value} / 100")
        self.hint_label.setText("提示：来回抚摸可提升好感度；投喂可恢复饱食度；睡觉可恢复精力。")


class PetWindow(QWidget):
    ACTIVE_TICK_MS = 40
    SLEEP_TICK_MS = 80
    FETCH_CROUCH_SECONDS = 0.24
    FETCH_DROP_SECONDS = 0.28
    FETCH_BOUNCE_SECONDS = 0.22
    INVITE_AFTER_SECONDS = 24.0
    INVITE_ROLL_SECONDS = 0.60
    INVITE_WAIT_SECONDS = 7.0

    def __init__(
        self,
        stats_store: StatsStore | None = None,
        sleep_after: float = 60.0,
        reminder_store: ReminderStore | None = None,
        settings_store: PetSettingsStore | None = None,
    ):
        super().__init__()
        self.store = stats_store or StatsStore()
        self.settings_store = settings_store or PetSettingsStore()
        self.stats: PetStats = self.store.load()
        self.growth_store = GrowthStore(self.store.path.with_name("growth.sqlite3"))
        self._stroke_affection = 0.0
        self._stroke_feedback_until = 0.0
        self.machine = PetStateMachine(sleep_after=sleep_after)
        self.animator = DogAnimator(self.machine.state, self.settings_store.load_skin())
        self.sound_mode = self.settings_store.load_sound_mode()
        self._effects: dict[str, QSoundEffect] = {}
        self._active_sound: tuple[str, bool] | None = None
        self._sound_pending = False

        self.setWindowTitle(APP_NAME)
        self.setWindowIcon(create_dog_icon(self.animator.skin))
        pet_size = self.settings_store.load_pet_size()
        self.setFixedSize(pet_size, pet_size)
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)
        self.setMouseTracking(True)

        self._last_tick = time.monotonic()
        self._last_idle_frame = None
        self._save_elapsed = 0.0
        # 只响应小狗自身窗口的 enter/leave，不轮询全局鼠标位置。
        self._cursor_near = False
        self._direction = random.choice((-1, 1))
        self._exact_x = 0.0
        self._walk_velocity = 0.0
        self._exact_y = 0.0
        self._bubble_text = ""
        self._bubble_remaining = 0.0
        self._reminder_active = False
        self._reminder_origin: tuple[float, float] | None = None
        self._fetch_game: FetchGame | None = None
        self._fetch_ball = FetchBall(self)
        self._returned_ball_direction: int | None = None
        self._returned_ball_started = 0.0
        self._ball_invitation: tuple[int, float] | None = None
        self._next_invitation = 0.0
        self._ball_hovered = False

        self._press_pos = QPoint()
        self._drag_offset = QPoint()
        self._was_dragged = False
        self._double_clicked = False
        self._stroke_last_pos: QPointF | None = None
        self._stroke_distance = 0.0
        self._stroke_reversals = 0
        self._stroke_direction = 0
        self._stroke_started = 0.0
        self._last_pet_time = 0.0

        self.menu = self._build_menu()
        self.tray = self._build_tray()
        self.machine.state_changed.connect(self._on_state_changed)
        self.machine.notification.connect(self._on_notification)
        self.move_to_initial_position()

        # 整点提醒独立于宠物状态机，确认前不会被抚摸、睡眠或菜单操作取消。
        self.reminders = WaterReminderController(
            self, store=reminder_store, hours=self.settings_store.load_reminder_hours(), defer_dialog=True,
        )
        self.reminders.set_enabled(self.reminder_action.isChecked())
        self.reminders.reminder_started.connect(self._on_reminder_started)
        self.reminders.reminder_acknowledged.connect(self._on_reminder_acknowledged)
        self.reminders.reminder_repeat.connect(self._on_reminder_repeat)
        self.reminders.reminder_snoozed.connect(self._on_reminder_snoozed)

        self.timer = QTimer(self)
        self.timer.setInterval(self.ACTIVE_TICK_MS)
        self.timer.timeout.connect(self.tick)
        self.timer.start()

    # ---------- 窗口、菜单与托盘 ----------
    def _build_menu(self) -> QMenu:
        menu = QMenu(self)
        menu.setStyleSheet(
            "QMenu { background: #FFFDF9; color: #493A34; border: 1px solid #E8D8CB; padding: 6px; }"
            "QMenu::item { padding: 7px 24px; border-radius: 5px; }"
            "QMenu::item:selected { background: #F7E7D2; }"
        )
        feed_menu = menu.addMenu("投喂食物")
        for food, amount in (("狗粮", 28.0), ("鸡腿", 42.0), ("饼干", 16.0)):
            action = QAction(food, self)
            action.triggered.connect(lambda checked=False, f=food, a=amount: self.feed(f, a))
            feed_menu.addAction(action)
        command_action = QAction("下达指令…", self)
        command_action.triggered.connect(self.open_command_dialog)
        status_action = QAction("查看状态", self)
        status_action.triggered.connect(self.show_status)
        home_action = QAction("回到右下角", self)
        home_action.triggered.connect(self.return_to_corner)
        size_menu = QMenu("小狗大小", menu)
        self.size_actions: dict[int, QAction] = {}
        for label, size in (("小巧", 120), ("偏小", 180), ("标准", 240), ("偏大", 320), ("超大", 400)):
            action = QAction(f"{label}（{size}）", self, checkable=True, checked=self.width() == size)
            action.triggered.connect(lambda checked=False, value=size: self.set_pet_size(value))
            size_menu.addAction(action)
            self.size_actions[size] = action
        custom_size_action = QAction("自定义大小…", self)
        custom_size_action.triggered.connect(self.choose_custom_size)
        size_menu.addAction(custom_size_action)
        skin_menu = QMenu("皮肤", menu)
        self.skin_actions = QActionGroup(skin_menu)
        self.skin_actions.setExclusive(True)
        for skin, label in PET_SKINS.items():
            action = skin_menu.addAction(label)
            action.setCheckable(True)
            action.setData(skin)
            action.setChecked(self.animator.skin == skin)
            self.skin_actions.addAction(action)
            action.triggered.connect(lambda checked=False, value=skin: self.set_skin(value))
        sounds_menu = QMenu("声音", menu)
        self.sound_actions = QActionGroup(sounds_menu)
        self.sound_actions.setExclusive(True)
        for mode, label in SOUND_MODES.items():
            action = sounds_menu.addAction(label)
            action.setCheckable(True)
            action.setChecked(self.sound_mode == mode)
            self.sound_actions.addAction(action)
            action.triggered.connect(
                lambda checked=False, value=mode: self.set_sound_mode(value),
            )
        self.reminder_action = QAction(
            "整点喝水提醒",
            self,
            checkable=True,
            checked=self.settings_store.load_reminder_enabled(),
        )
        self.reminder_action.triggered.connect(self.set_reminder_enabled)
        self.sleep_action = QAction("让豆豆睡觉", self)
        self.sleep_action.triggered.connect(self.toggle_sleep)
        self.top_action = QAction("总在最前", self, checkable=True, checked=True)
        self.top_action.triggered.connect(self.set_always_on_top)
        quit_action = QAction("退出", self)
        quit_action.triggered.connect(self.quit_app)
        menu.addAction(command_action)
        menu.addAction(status_action)
        menu.addAction(home_action)
        menu.addMenu(size_menu)
        menu.addMenu(skin_menu)
        menu.addSeparator()
        menu.addMenu(sounds_menu)
        menu.addAction(self.reminder_action)
        menu.addAction("喝水提醒设置…", self.open_reminder_settings)
        menu.addAction(self.sleep_action)
        menu.addAction(self.top_action)
        menu.addSeparator()
        menu.addAction(quit_action)
        return menu

    def _build_tray(self) -> QSystemTrayIcon:
        tray = QSystemTrayIcon(self.windowIcon(), self)
        tray.setToolTip("豆豆｜双击摸头，右键投喂或查看状态")
        tray.setContextMenu(self.menu)
        tray.activated.connect(self._tray_activated)
        if QSystemTrayIcon.isSystemTrayAvailable():
            tray.show()
        return tray

    def _tray_activated(self, reason):
        if reason == QSystemTrayIcon.ActivationReason.DoubleClick:
            self.show()
            self.raise_()
            self.pat()

    def move_to_initial_position(self):
        screen = QGuiApplication.primaryScreen()
        area = screen.availableGeometry() if screen else QRectF(0, 0, 1280, 720).toRect()
        self._set_position(area.right() - self.width() - 100, area.bottom() - self.height() + 1)

    def _set_position(self, x: float, y: float):
        self._exact_x = float(x)
        self._exact_y = float(y)
        self.move(round(x), round(y))

    def current_screen_area(self):
        screen = QGuiApplication.screenAt(self.frameGeometry().center()) or QGuiApplication.primaryScreen()
        return screen.availableGeometry() if screen else self.geometry()

    def set_skin(self, skin: str) -> None:
        if not self.animator.set_skin(skin):
            for action in self.skin_actions.actions():
                action.setChecked(action.data() == self.animator.skin)
            self.show_bubble("暂时无法加载这款皮肤")
            return

        icon = create_dog_icon(self.animator.skin)
        self.setWindowIcon(icon)
        QApplication.instance().setWindowIcon(icon)
        self.tray.setIcon(icon)
        for action in self.skin_actions.actions():
            action.setChecked(action.data() == self.animator.skin)
        if not self.settings_store.save_skin(skin):
            self.show_bubble("皮肤已切换，暂时无法保存设置")
        self._last_idle_frame = None
        self.update()

    def set_always_on_top(self, enabled: bool):
        position = self.pos()
        flags = self.windowFlags()
        flags = flags | Qt.WindowType.WindowStaysOnTopHint if enabled else flags & ~Qt.WindowType.WindowStaysOnTopHint
        self.setWindowFlags(flags)
        self.top_action.setChecked(bool(enabled))
        self._set_position(position.x(), position.y())
        self.show()

    # ---------- 尺寸、狗叫、气泡与提醒 ----------
    def set_pet_size(self, size: int):
        """按逻辑坐标缩放绘制，并保存实际窗口边长。"""
        size = max(MIN_PET_SIZE, min(MAX_PET_SIZE, int(size)))
        area = self.current_screen_area()
        anchor = self.frameGeometry().bottomRight()
        self.setFixedSize(size, size)
        x = max(area.left(), min(anchor.x() - size + 1, area.right() - size + 1))
        y = max(area.top(), min(anchor.y() - size + 1, area.bottom() - size + 1))
        self._set_position(x, y)
        for preset, action in self.size_actions.items():
            action.setChecked(preset == size)
        self.settings_store.save_pet_size(size)
        self.show_bubble(f"主人，我现在是 {size} 像素大小")
        self.update()

    def choose_custom_size(self):
        size, accepted = QInputDialog.getInt(
            self,
            "自定义小狗大小",
            f"窗口边长（{MIN_PET_SIZE}～{MAX_PET_SIZE} 像素）：",
            self.width(),
            MIN_PET_SIZE,
            MAX_PET_SIZE,
            20,
        )
        if accepted:
            self.set_pet_size(size)

    def return_to_corner(self):
        self._clear_fetch()
        if self.machine.state in (PetState.WALK, PetState.IDLE):
            self.machine.request_idle_action(IdleAction.REST)
        self._direction = -1
        self._walk_velocity = 0.0
        self.animator.walking_to_stop = False
        area = self.current_screen_area()
        self._set_position(
            area.right() - self.width() - 24,
            area.bottom() - self.height() + 1,
        )
        self.show_bubble("主人，我回到右下角啦～")

    def bark(self, *, reminder: bool = False):
        self.play_sound(BARK_SOUND, reminder=reminder)

    def play_sound(self, asset: str, *, reminder: bool = False):
        if self.sound_mode == "mute" or (self.sound_mode == "reminder" and not reminder):
            return
        if self._active_sound is not None:
            active_asset, active_reminder = self._active_sound
            if self._sound_pending or self._effects[active_asset].isPlaying():
                if active_reminder or (not reminder and (asset != LEVEL_SOUND or active_asset == asset)):
                    return
                self._stop_sound()
        effect = self._effects.get(asset)
        if effect is None:
            effect = QSoundEffect(self)
            self._effects[asset] = effect
            effect.setLoopCount(1)
            effect.setVolume(0.75)
            effect.statusChanged.connect(self._play_pending_sound)
            effect.setSource(QUrl.fromLocalFile(str(resource_path(asset))))
        self._active_sound = asset, reminder
        self._sound_pending = True
        self._play_pending_sound()

    def _play_pending_sound(self):
        if not self._sound_pending or self._active_sound is None:
            return
        effect = self._effects[self._active_sound[0]]
        status = effect.status()
        if status in (QSoundEffect.Status.Ready, QSoundEffect.Status.Error):
            self._sound_pending = False
        if status == QSoundEffect.Status.Ready:
            effect.play()

    def set_sound_mode(self, mode: str):
        self.sound_mode = mode
        self._stop_sound()
        if self.settings_store.save_sound_mode(mode):
            self.show_bubble(f"声音：{SOUND_MODES[mode]}")
        else:
            self.show_bubble("声音已切换，暂时无法保存设置")

    def open_reminder_settings(self):
        hours = self.reminders.hours
        dialog = QDialog(self)
        dialog.setWindowTitle("喝水提醒设置")
        layout = QFormLayout(dialog)
        start, end = QSpinBox(), QSpinBox()
        for field, hour in ((start, hours.start), (end, hours.end)):
            field.setRange(0, 23)
            field.setSuffix(":00")
            field.setValue(hour)
        layout.addRow("首个整点", start)
        layout.addRow("最后一个整点", end)
        days_row = QHBoxLayout()
        days = [QCheckBox(label) for label in "一二三四五六日"]
        for day, checkbox in enumerate(days):
            checkbox.setChecked(day in hours.days)
            days_row.addWidget(checkbox)
        layout.addRow("星期", days_row)
        error = QLabel()
        layout.addRow(error)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel,
        )
        layout.addRow(buttons)

        def save():
            selected_days = tuple(day for day, checkbox in enumerate(days) if checkbox.isChecked())
            if start.value() > end.value() or not selected_days:
                error.setText("请选择至少一天，且首个整点不能晚于最后一个整点。")
                return
            updated = ReminderHours(start.value(), end.value(), selected_days)
            if not self.settings_store.save_reminder_hours(updated):
                error.setText("暂时无法保存提醒设置。")
                return
            self.reminders.hours = updated
            self.reminders.previous_check = None
            dialog.accept()

        buttons.accepted.connect(save)
        buttons.rejected.connect(dialog.reject)
        self._place_dialog_near_pet(dialog)
        dialog.exec()

    def set_reminder_enabled(self, enabled: bool):
        """右键开关整点调度，并保存选择。"""
        enabled = bool(enabled)
        self.reminders.set_enabled(enabled)
        self.reminder_action.setChecked(enabled)
        self.settings_store.save_reminder_enabled(enabled)
        if not enabled and self._reminder_active:
            self._restore_reminder_position()
        self.show_bubble("整点喝水提醒已开启" if enabled else "整点喝水提醒已关闭")

    def _on_reminder_started(self, slot: str):
        self._clear_fetch()
        self._reminder_origin = self._exact_x, self._exact_y
        self._reminder_active = True
        self.machine.request_walk()

    def _restore_reminder_position(self):
        if self._active_sound is not None and self._active_sound[1]:
            self._stop_sound()
        self._reminder_active = False
        self.machine.request_idle_action(IdleAction.SIT)
        if self._reminder_origin is not None:
            self._set_position(*self._reminder_origin)
            self._reminder_origin = None
            self._update_movement(0.0)

    def _on_reminder_snoozed(self, minutes: int):
        self._restore_reminder_position()
        self.show_bubble(f"{minutes} 分钟后再提醒")

    def _place_reminder_dialog(self):
        """优先把提醒框放在小狗上方，空间不足时放到侧面。"""
        dialog = self.reminders.dialog
        if dialog is None:
            return
        area = self.current_screen_area()
        center = area.center()
        x = center.x() - dialog.width() // 2
        y = center.y() - self.height() // 2 - dialog.height() - 24
        if y < area.top() + 12:
            y = max(area.top() + 12, center.y() - dialog.height() // 2)
            right_x = center.x() + self.width() // 2 + 24
            left_x = center.x() - self.width() // 2 - 24 - dialog.width()
            x = right_x if right_x + dialog.width() <= area.right() else left_x
        x = max(area.left() + 8, min(x, area.right() - dialog.width() - 7))
        y = max(area.top() + 8, min(y, area.bottom() - dialog.height() - 7))
        dialog.move(x, y)

    def _on_reminder_acknowledged(self, slot: str):
        self._restore_reminder_position()
        self.show_bubble("主人真棒，休息好再继续～")

    def _on_reminder_repeat(self):
        self.show_bubble("主人，还没确认喝水休息哦～", 5.0)
        self._place_reminder_dialog()

    def show_bubble(self, text: str, seconds: float = 2.4):
        self._bubble_text = text
        self._bubble_remaining = seconds
        self.update()

    def _on_notification(self, text: str):
        self.show_bubble(text)

    def wake(self) -> bool:
        if not self.machine.wake():
            return False
        self.animator.start_command_action("wake")
        self.play_sound(WAKE_SOUND)
        return True

    def greet(self):
        self.machine.on_pat(greeting=True)
        self.animator.emit_hearts()
        self.show_bubble("主人，我来啦！汪～")
        self.bark()

    def _place_dialog_near_pet(self, dialog: QDialog, gap: int = 18):
        """把交互弹窗放到小狗头顶，并在屏幕边缘自动换到可用空间。"""
        dialog.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)
        dialog.ensurePolished()
        dialog.adjustSize()
        area = self.current_screen_area()
        pet = self.frameGeometry()
        width, height = dialog.width(), dialog.height()
        margin = 8
        x = pet.center().x() - width // 2
        y = pet.top() - height - gap

        # 通常在头顶；拖到屏幕顶部时，依次尝试下方、右侧和左侧，避免遮挡小狗。
        if y < area.top() + margin:
            below = pet.bottom() + gap
            right = pet.right() + gap
            left = pet.left() - width - gap
            if below + height <= area.bottom() - margin:
                y = below
            elif right + width <= area.right() - margin:
                x, y = right, pet.center().y() - height // 2
            else:
                x, y = left, pet.center().y() - height // 2

        x = max(area.left() + margin, min(x, area.right() - width - margin + 1))
        y = max(area.top() + margin, min(y, area.bottom() - height - margin + 1))
        dialog.move(x, y)

    def _create_command_dialog(self) -> QDialog:
        dialog = QDialog(self)
        dialog.setWindowTitle("指挥豆豆")
        layout = QGridLayout(dialog)

        commands = ("坐下", "伸懒腰", "散步", "捡球", "睡觉", "回到右下角", "投喂", "叫一个", "握手", "摇尾巴")
        buttons = {}
        self.growth_store.refresh()

        def posture_command():
            sitting = self.machine.state == PetState.IDLE and self.machine.idle_action == IdleAction.SIT
            return "站起来" if sitting else "坐下"

        def refresh_posture():
            label = posture_command()
            if buttons["坐下"].text() != label:
                buttons["坐下"].setText(label)

        def refresh(*_):
            refresh_posture()
            state = self.machine.state
            buttons["散步"].setText("停止散步" if state == PetState.WALK else "散步")
            buttons["睡觉"].setText("叫醒" if state == PetState.SLEEP else "睡觉")
            unlocked = self.growth_store.growth.level >= HANDSHAKE_LEVEL
            buttons["握手"].setEnabled(unlocked)
            buttons["握手"].setText("握手" if unlocked else f"握手 · Lv. {HANDSHAKE_LEVEL} 解锁")

        def select(command: str):
            if command == "坐下":
                command = posture_command()
            elif command == "散步" and self.machine.state == PetState.WALK:
                command = "停下"
            elif command == "睡觉" and self.machine.state == PetState.SLEEP:
                command = "叫醒"
            self.execute_command(command)
            refresh()

        for index, command in enumerate(commands):
            button = QPushButton(command, dialog)
            button.setMinimumSize(110, 34)
            button.setAutoDefault(False)
            button.clicked.connect(lambda checked=False, value=command: select(value))
            buttons[command] = button
            layout.addWidget(button, index // 2, index % 2)

        refresh()
        connection = self.machine.state_changed.connect(refresh)
        tick_connection = self.timer.timeout.connect(refresh_posture)
        dialog.destroyed.connect(lambda: QObject.disconnect(connection))
        dialog.destroyed.connect(lambda: QObject.disconnect(tick_connection))
        close_button = QPushButton("关闭", dialog)
        close_button.setAutoDefault(False)
        close_button.clicked.connect(dialog.close)
        layout.addWidget(close_button, (len(commands) + 1) // 2, 0, 1, 2)
        self._place_dialog_near_pet(dialog)
        return dialog

    def open_command_dialog(self):
        dialog = self._create_command_dialog()
        dialog.exec()
        dialog.deleteLater()

    def execute_command(self, command: str) -> bool:
        text = command.strip().replace("豆豆", "").strip(" ，。！!,.~～")
        if not text:
            return False
        if text in ("捡球", "扔球"):
            return self.start_fetch()
        self._clear_fetch()
        if "握手" in text:
            if self.growth_store.growth.level < HANDSHAKE_LEVEL:
                self.show_bubble(f"握手将在 Lv. {HANDSHAKE_LEVEL} 解锁")
                return False
            self.machine.request_idle_action(IdleAction.HANDSHAKE)
            self.show_bubble("来，把爪爪给你！")
        elif "坐下" in text or text == "坐":
            self.machine.request_idle_action(IdleAction.SIT)
            self.show_bubble("主人，我坐好啦！")
        elif text in ("站起来", "站立", "起来"):
            self.machine.request_idle_action(IdleAction.REST)
            self.show_bubble("主人，我站起来啦！")
        elif text == "摇尾巴":
            if self.machine.state != PetState.IDLE or self.machine.idle_action not in (IdleAction.REST, IdleAction.SIT):
                self.machine.request_idle_action(IdleAction.REST)
            else:
                self.machine.register_interaction()
            self.animator.start_tail_wag()
            self.show_bubble("尾巴摇起来啦！")
        elif "伸懒腰" in text:
            self.machine.request_idle_action(IdleAction.STRETCH)
            self.show_bubble("主人，看我伸个懒腰！")
        elif any(word in text for word in ("散步", "走走")):
            self.machine.request_walk()
            self.show_bubble("主人，去散步啦！")
        elif any(word in text for word in ("停下", "别动", "站住")):
            self.machine.request_idle_action(IdleAction.REST)
            self.show_bubble("主人，我不动啦！")
        elif "睡觉" in text or "晚安" in text:
            self.machine.request_sleep()
        elif any(word in text for word in ("叫醒", "起床", "醒醒")):
            self.wake()
        elif any(word in text for word in ("回到右下角", "回右下角", "回到角落", "回来")):
            self.return_to_corner()
            self.bark()
        elif any(word in text for word in ("投喂", "吃饭", "吃东西")):
            self.feed("狗粮", 28.0)
        elif any(word in text for word in ("叫一个", "汪汪", "说话", "你好", "在吗")):
            if not self.pat(nuzzle=False):
                self.show_bubble("主人！汪汪！")
            self.bark()
            if self.machine.state == PetState.HAPPY:
                self.animator.start_command_action("bark")
        else:
            self.show_bubble("主人，这个我还没学会")
            return False
        return True

    # ---------- 数值行为 ----------
    def pat(
        self, continuous: bool = False, *, nuzzle: bool = True, position: QPointF | None = None,
    ) -> bool:
        if self.machine.state == PetState.SLEEP:
            self.show_bubble("Zzz… 双击叫醒我")
            return False
        self.machine.on_pat(greeting=not nuzzle)
        if nuzzle:
            lean = -1.0 if position is not None and position.x() < self.width() / 2 else 1.0
            self.animator.start_pet_reaction(continuous=continuous, lean=lean)
        before = self.stats.affection
        self.stats.adjust(
            affection=1.0 if continuous else 0.4,
            mood=4.0 if continuous else 2.0,
        )
        self.animator.emit_hearts(6 if continuous else 3, beside_face=nuzzle)
        gained = self.stats.affection - before
        if continuous:
            now = time.monotonic()
            if now > self._stroke_feedback_until:
                self._stroke_affection = 0.0
            self._stroke_affection += gained
            self._stroke_feedback_until = now + 2.4
            gained = self._stroke_affection
        else:
            self._stroke_feedback_until = 0.0
        feedback = f"好感度 +{gained:.1f}" if gained >= 0.05 else "豆豆很享受你的抚摸"
        self._save_elapsed = 8.0
        return self._show_growth_feedback("pat", feedback, play_level_sound=nuzzle)

    def _show_growth_feedback(
        self, action: str, feedback: str, *, earns_xp: bool = True, play_level_sound: bool = True,
    ) -> bool:
        earned, leveled_up = self.growth_store.record(action, earns_xp=earns_xp)
        if leveled_up:
            self.animator.emit_hearts(12)
            level = self.growth_store.growth.level
            message = f"豆豆升到 Lv. {level}！"
            if level == HANDSHAKE_LEVEL:
                message = f"升到 Lv. {level}，解锁握手！"
            self.show_bubble(message, 4.0)
            if play_level_sound:
                self.play_sound(LEVEL_SOUND)
        else:
            self.show_bubble(f"{feedback} · 经验 +{earned}" if earned else feedback)
        return leveled_up

    def feed(self, food: str = "狗粮", amount: float = 28.0):
        before = self.stats.satiety
        if before >= 99.95:
            self._show_growth_feedback("feed", "豆豆已经吃饱啦", earns_xp=False)
            return
        self.stats.adjust(satiety=amount, mood=7.0, energy=3.0, affection=1.2)
        self.machine.on_feed()
        self.animator.show_food(food)
        self.animator.emit_hearts(5)
        gained = self.stats.satiety - before
        feedback = f"{food} · 饱食度 {gained:+.1f}"
        if not self._show_growth_feedback("feed", feedback, earns_xp=gained >= 1.0):
            self.play_sound(FEED_SOUND)
        self.store.save(self.stats)

    def show_status(self):
        dialog = StatusDialog(self)
        self._place_dialog_near_pet(dialog)
        dialog.exec()

    def toggle_sleep(self):
        if not self.wake():
            self.machine.request_sleep()

    def save_stats(self):
        self.store.save(self.stats)

    # ---------- 捡球 ----------
    def start_fetch(self) -> bool:
        if self._reminder_active or self.machine.state in (PetState.SLEEP, PetState.DRAG):
            self.show_bubble("豆豆现在玩不了球")
            return False
        if self._fetch_game is not None:
            return False

        area = self.current_screen_area()
        origin = self._exact_x
        left_space = origin - area.left()
        right_edge = area.right() - self.width() + 1
        right_space = right_edge - origin
        direction = 1 if right_space >= left_space else -1
        distance = min(max(left_space, right_space), self.width() * .9)
        if distance < 24:
            self.show_bubble("这里有点挤，换个位置玩球吧")
            return False
        target = origin + direction * distance
        radius = self.width() * .042
        ball_x = target + (0.5 + direction * .30) * self.width()
        ball_y = min(area.bottom() - radius, self._exact_y + self.height() * .86)

        self._returned_ball_direction = None
        self._ball_invitation = None
        self._set_ball_hovered(False)
        self._fetch_game = FetchGame(origin, target, ball_x, ball_y, direction)
        ball_size = max(12, round(radius * 2.5))
        self._fetch_ball.setFixedSize(ball_size, ball_size)
        self._fetch_ball.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, self.top_action.isChecked())
        self._walk_velocity = 0.0
        self.animator.walking_to_stop = False
        self.machine.request_walk()
        self._direction = direction
        self.animator.walk_direction = direction
        self.show_bubble("豆豆，捡球！", 0.8)
        return True

    def _clear_fetch(self):
        self._fetch_game = None
        self._returned_ball_direction = None
        self._ball_invitation = None
        self._set_ball_hovered(False)
        self._fetch_ball.hide()

    def _update_fetch(self, game: FetchGame, dt: float):
        game.elapsed += dt
        throw_duration = 0.45
        if not game.carrying:
            progress = min(1.0, game.elapsed / throw_duration)
            start_x = game.origin_x + self.width() / 2
            arc = math.sin(math.pi * progress) * min(48, self.height() * .22)
            self._fetch_ball.show_at(start_x + (game.ball_x - start_x) * progress, game.ball_y - arc)

        if game.elapsed < self.FETCH_CROUCH_SECONDS:
            return
        goal = game.origin_x if game.carrying else game.target_x
        dx = goal - self._exact_x
        speed = max(125.0, self.width() * .85)
        motion = math.copysign(min(abs(dx), speed * dt), dx)
        self._set_position(self._exact_x + motion, self._exact_y)
        animated_step = math.copysign(min(abs(motion), 105 * dt), motion)
        self.animator.advance_walk(animated_step, pacing=False)
        if abs(dx) > speed * dt:
            return
        if not game.carrying:
            if game.elapsed < throw_duration:
                return
            game.carrying = True
            self._fetch_ball.hide()
            return

        self._fetch_game = None
        self._returned_ball_direction = -game.direction
        self._returned_ball_started = self.animator.time
        self.machine.request_idle_action(IdleAction.SIT)
        self.animator.emit_hearts(3)
        self.animator.start_tail_wag()
        self.show_bubble("叼回来啦！点球再扔一次")

    def _update_ball_invitation(self, quiet_pose: bool) -> None:
        seated = self.machine.state == PetState.IDLE and self.machine.idle_action == IdleAction.SIT
        offer_duration = self.INVITE_WAIT_SECONDS + 2 * self.INVITE_ROLL_SECONDS
        if self._ball_invitation is not None:
            _, started = self._ball_invitation
            elapsed = self.animator.time - started
            if not seated or self._reminder_active or elapsed >= offer_duration:
                self._ball_invitation = None
                self._set_ball_hovered(False)
            elif elapsed >= offer_duration - self.INVITE_ROLL_SECONDS:
                self._set_ball_hovered(False)
            return

        if (not seated or not quiet_pose or self._fetch_game is not None or self._reminder_active
                or self._returned_ball_direction is not None or self._cursor_near or self._bubble_remaining > 0
                or self.machine.inactivity < self.INVITE_AFTER_SECONDS or self.animator.time < self._next_invitation
                or self.machine.inactivity + offer_duration >= self.machine.sleep_after
                or self.machine.state_elapsed + offer_duration >= self.machine.idle_duration):
            return

        area = self.current_screen_area()
        left_space = self._exact_x - area.left()
        right_space = area.right() + 1 - self.width() - self._exact_x
        if max(left_space, right_space) < 24:
            return
        direction = 1 if right_space >= left_space else -1
        self._ball_invitation = direction, self.animator.time
        self._next_invitation = self.animator.time + random.uniform(75.0, 105.0)

    def _invitation_roll(self) -> tuple[float, bool]:
        _, started = self._ball_invitation
        elapsed = self.animator.time - started
        if elapsed < self.INVITE_ROLL_SECONDS:
            return elapsed / self.INVITE_ROLL_SECONDS, False
        returning = elapsed - self.INVITE_ROLL_SECONDS - self.INVITE_WAIT_SECONDS
        if returning >= 0:
            return max(0.0, 1 - returning / self.INVITE_ROLL_SECONDS), False
        return 1.0, True

    # ---------- 状态、运动与自动保存 ----------
    def _on_state_changed(self, old_state: PetState, new_state: PetState):
        if self.timer.interval() != self.ACTIVE_TICK_MS:
            self.timer.setInterval(self.ACTIVE_TICK_MS)
        if new_state != PetState.WALK and self._fetch_game is not None:
            self._clear_fetch()
        elif new_state != PetState.IDLE:
            self._returned_ball_direction = None
            self._ball_invitation = None
            self._set_ball_hovered(False)
        if new_state == PetState.SLEEP:
            self.play_sound(SLEEP_SOUND)
        elif old_state == PetState.SLEEP and self._active_sound == (SLEEP_SOUND, False):
            self._stop_sound()
        if new_state == PetState.DRAG:
            self._walk_velocity = 0.0
        self.animator.set_state(new_state)
        self.animator.idle_action = self.machine.idle_action
        self.animator.happy_reason = self.machine.happy_reason
        self.sleep_action.setText("叫醒豆豆" if new_state == PetState.SLEEP else "让豆豆睡觉")
        if new_state == PetState.WALK:
            area = self.current_screen_area()
            if self.x() <= area.left() + 5:
                self._direction = 1
            elif self.x() + self.width() >= area.right() - 5:
                self._direction = -1
            else:
                self._direction = random.choice((-1, 1))

    def tick(self):
        now = time.monotonic()
        dt = max(0.001, min(0.1, now - self._last_tick))
        self._last_tick = now
        self.animator.advance(dt)
        self.animator.happy_reason = self.machine.happy_reason
        self._bubble_remaining = max(0.0, self._bubble_remaining - dt)

        if self._reminder_active:
            self.machine.register_interaction()
        if self._fetch_game is not None:
            self.machine.register_interaction()
        else:
            self.machine.update(dt, self.stats)
        self.animator.idle_action = self.machine.idle_action
        self.animator.idle_elapsed = self.machine.state_elapsed
        self.stats.update(
            dt,
            sleeping=self.machine.state == PetState.SLEEP,
            active=self.machine.state == PetState.WALK,
        )
        self._update_movement(dt)

        self._save_elapsed += dt
        if self._save_elapsed >= 8.0:
            self.store.save(self.stats)
            self._save_elapsed = 0.0
        idle_frame = self.animator.idle_wag_frame()
        self._update_ball_invitation(idle_frame is not None)
        ball = self._playable_ball()
        frame = None
        if (idle_frame is not None and self._fetch_game is None and not self._reminder_active
                and (ball is None or ball[2])):
            bubble = self._bubble_text if self._bubble_remaining > 0 else ""
            frame = idle_frame, bubble, ball, self._ball_hovered
        if frame is None or frame != self._last_idle_frame:
            self.update()
        self._last_idle_frame = frame

        settled_sleep = (
            self.machine.state == PetState.SLEEP
            and self.animator.transition_elapsed >= self.animator.SETTLE_SECONDS
            and not self.animator.hearts
            and not self._reminder_active
        )
        interval = self.SLEEP_TICK_MS if settled_sleep else self.ACTIVE_TICK_MS
        if self.timer.interval() != interval:
            self.timer.setInterval(interval)

    def _update_movement(self, dt: float):
        state = self.machine.state
        area = self.current_screen_area()
        bottom = area.bottom() - self.height() + 1
        x, y = self._exact_x, self._exact_y

        if self._reminder_active:
            self._walk_velocity = 0.0
            self.animator.walking_to_stop = False
            # 提醒期间跑向屏幕正中央，忽略普通游走和重力。
            target_x = area.center().x() - self.width() / 2
            target_y = area.center().y() - self.height() / 2
            dx, dy = target_x - x, target_y - y
            distance = math.hypot(dx, dy)
            if distance > 3:
                step = min(distance, 620 * dt)
                x += dx / distance * step
                y += dy / distance * step
                self._direction = 1 if dx >= 0 else -1
                # 提醒移动比散步快，限制步态帧频。
                self.animator.advance_walk(self._direction * min(step, 75 * dt), pacing=False)
            else:
                x, y = target_x, target_y
                if self.machine.state == PetState.WALK:
                    self.machine.transition(PetState.IDLE)
                    self.machine.idle_action = IdleAction.SIT
            self._set_position(x, y)
            if (x, y) == (target_x, target_y) and self.reminders.reveal_dialog():
                self.show_bubble("主人，该喝水休息啦！", 5.0)
                self._place_reminder_dialog()
                self.bark(reminder=True)
            return

        if self._fetch_game is not None:
            self._update_fetch(self._fetch_game, dt)
            return

        pacing = state == PetState.IDLE and self.machine.idle_action == IdleAction.PACE
        stopping = state == PetState.IDLE and self.machine.idle_action in (IdleAction.REST, IdleAction.SIT)
        walking = state == PetState.WALK
        if walking or pacing or stopping:
            speed = 55 if walking else 12 if pacing else 0
            target = self._direction * speed
            change = max(-300 * dt, min(300 * dt, target - self._walk_velocity))
            next_velocity = self._walk_velocity + change
            x += (self._walk_velocity + next_velocity) * dt / 2
            self._walk_velocity = next_velocity
        else:
            self._walk_velocity = 0.0

        min_x, max_x = area.left(), area.right() - self.width() + 1
        if x <= min_x:
            x = min_x
            self._direction = 1
            self._walk_velocity = 0.0
        elif x >= max_x:
            x = max_x
            self._direction = -1
            self._walk_velocity = 0.0
        if walking or pacing or stopping:
            self.animator.advance_walk(x - self._exact_x, pacing=pacing)
        self.animator.walking_to_stop = stopping and abs(self._walk_velocity) > 0.1
        y = max(area.top(), min(y, bottom))
        self._set_position(x, y)

    # ---------- 鼠标手势 ----------
    def mousePressEvent(self, event: QMouseEvent):
        if event.button() == Qt.MouseButton.LeftButton:
            self._press_pos = event.globalPosition().toPoint()
            self._drag_offset = self._press_pos - self.frameGeometry().topLeft()
            self._was_dragged = False
            self._stroke_last_pos = None
            event.accept()
        else:
            super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent):
        if event.buttons() & Qt.MouseButton.LeftButton:
            distance = (event.globalPosition().toPoint() - self._press_pos).manhattanLength()
            if distance > 6 and not self._was_dragged:
                self._was_dragged = True
                self.machine.on_drag_start()
                self.setCursor(Qt.CursorShape.ClosedHandCursor)
            if self._was_dragged:
                target = event.globalPosition().toPoint() - self._drag_offset
                self.animator.follow_drag(target.x() - self._exact_x)
                self._set_position(target.x(), target.y())
            event.accept()
            return
        self._set_ball_hovered(self._over_playable_ball(event.position()))
        if self._ball_hovered:
            self._stroke_last_pos = None
            self.animator.end_stroking()
        else:
            self._track_stroke(event.position())
        super().mouseMoveEvent(event)

    def _track_stroke(self, position: QPointF):
        """识别无按键的来回移动：至少两次换向且累计距离足够。"""
        now = time.monotonic()
        last = self._stroke_last_pos
        if last is None or now - self._stroke_started > 1.4:
            self._stroke_last_pos = QPointF(position)
            self._stroke_distance = 0.0
            self._stroke_reversals = 0
            self._stroke_direction = 0
            self._stroke_started = now
            return
        dx, dy = position.x() - last.x(), position.y() - last.y()
        self._stroke_distance += math.hypot(dx, dy)
        direction = 1 if dx > 2 else (-1 if dx < -2 else 0)
        if direction:
            if self._stroke_direction and direction != self._stroke_direction:
                self._stroke_reversals += 1
                self.animator.continue_stroking()
            self._stroke_direction = direction
        self._stroke_last_pos = QPointF(position)
        if self._stroke_reversals >= 2 and self._stroke_distance >= 70 and now - self._last_pet_time > 1.5:
            self._last_pet_time = now
            self.pat(continuous=True, position=position)
            self._stroke_last_pos = None

    def mouseReleaseEvent(self, event: QMouseEvent):
        if event.button() == Qt.MouseButton.LeftButton:
            self.setCursor(Qt.CursorShape.OpenHandCursor)
            if self._double_clicked:
                self._double_clicked = False
            elif self._was_dragged:
                self.machine.on_drag_end()
            else:
                if self._over_playable_ball(event.position()):
                    self.start_fetch()
                else:
                    self.pat(position=event.position())
            self._was_dragged = False
            event.accept()
        else:
            super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event: QMouseEvent):
        if event.button() == Qt.MouseButton.LeftButton:
            self._double_clicked = True
            if not self.wake():
                self.pat(position=event.position())
            event.accept()
        else:
            super().mouseDoubleClickEvent(event)

    def enterEvent(self, event):
        self.setCursor(Qt.CursorShape.OpenHandCursor)
        self._cursor_near = True
        self._stroke_last_pos = None
        if self.machine.state != PetState.SLEEP:
            self.machine.register_interaction()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._set_ball_hovered(False)
        self._cursor_near = False
        self._stroke_last_pos = None
        self.animator.end_stroking()
        super().leaveEvent(event)

    def contextMenuEvent(self, event):
        self.sleep_action.setText("叫醒豆豆" if self.machine.state == PetState.SLEEP else "让豆豆睡觉")
        self.menu.exec(event.globalPos())

    # ---------- 绘制与退出 ----------
    def _returned_ball_center(self) -> QPointF | None:
        if (self._returned_ball_direction is not None and self.machine.state == PetState.IDLE
                and self.machine.idle_action == IdleAction.SIT):
            elapsed = self.animator.time - self._returned_ball_started
            drop = min(1.0, elapsed / self.FETCH_DROP_SECONDS)
            bounce = min(1.0, max(0.0, (elapsed - self.FETCH_DROP_SECONDS) / self.FETCH_BOUNCE_SECONDS))
            x = 120 + self._returned_ball_direction * (69 + 13 * drop)
            y = 107 + 98 * drop ** 2 - 13 * math.sin(math.pi * bounce)
            return QPointF(x, y)
        return None

    def _returned_ball_settled(self) -> bool:
        return self.animator.time - self._returned_ball_started >= self.FETCH_DROP_SECONDS + self.FETCH_BOUNCE_SECONDS

    def _playable_ball(self) -> tuple[QPointF, float, bool] | None:
        if self._ball_invitation is not None:
            direction, _ = self._ball_invitation
            roll, ready = self._invitation_roll()
            distance = 48 + 34 * (roll * roll * (3 - 2 * roll))
            return QPointF(120 + direction * distance, 205), 4 + 6 * roll, ready
        if (center := self._returned_ball_center()) is not None:
            return center, 10.0, self._returned_ball_settled()
        return None

    def _over_playable_ball(self, position: QPointF) -> bool:
        ball = self._playable_ball()
        if ball is None or not ball[2]:
            return False
        offset = position / (self.width() / WINDOW_SIZE) - ball[0]
        return math.hypot(offset.x(), offset.y()) <= 15

    def _set_ball_hovered(self, hovered: bool) -> None:
        if hovered != self._ball_hovered:
            self._ball_hovered = hovered
            self.setCursor(Qt.CursorShape.PointingHandCursor if hovered else Qt.CursorShape.OpenHandCursor)
            self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        scale = self.width() / WINDOW_SIZE
        painter.scale(scale, scale)
        crouch = 0.0
        if self._fetch_game is not None and self._fetch_game.elapsed < self.FETCH_CROUCH_SECONDS:
            crouch = math.sin(math.pi * self._fetch_game.elapsed / self.FETCH_CROUCH_SECONDS)
        painter.save()
        if self._ball_invitation is not None:
            direction, _ = self._ball_invitation
            roll, _ = self._invitation_roll()
            painter.translate(120, 200)
            painter.rotate(direction * 5 * math.sin(math.pi * roll))
            painter.translate(-120, -200)
        self.animator.paint(painter, self._cursor_near, self._direction, crouch=crouch)
        painter.restore()
        if self._fetch_game is not None and self._fetch_game.carrying:
            draw_fetch_ball(painter, QPointF(120 + self.animator.walk_direction * 69, 107), 10)
        elif (ball := self._playable_ball()) is not None:
            center, radius, ready = ball
            if self._ball_hovered and ready:
                painter.setPen(QPen(QColor("#FFCB8F"), 1.7))
                painter.setBrush(QColor(255, 202, 135, 85))
                painter.drawEllipse(center, 15, 15)
            draw_fetch_ball(painter, center, radius)
        if self._bubble_remaining > 0 and self._bubble_text:
            painter.setFont(QFont("Microsoft YaHei UI", 10, QFont.Weight.DemiBold))
            width = min(226, painter.fontMetrics().horizontalAdvance(self._bubble_text) + 26)
            rect = QRectF((WINDOW_SIZE - width) / 2, 1, width, 31)
            painter.setPen(QPen(QColor("#E5CBBB"), 1.5))
            painter.setBrush(QColor(255, 253, 249, 245))
            painter.drawRoundedRect(rect, 12, 12)
            painter.setPen(QColor("#513B31"))
            painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, self._bubble_text)
        painter.end()

    def _stop_sound(self):
        active = self._active_sound
        self._active_sound = None
        self._sound_pending = False
        if active is not None:
            self._effects[active[0]].stop()

    def closeEvent(self, event):
        self._clear_fetch()
        self.save_stats()
        self.reminders.shutdown()
        self._stop_sound()
        event.accept()

    def quit_app(self):
        self._clear_fetch()
        self.save_stats()
        self.reminders.shutdown()
        self._stop_sound()
        self.tray.hide()
        QApplication.instance().quit()
