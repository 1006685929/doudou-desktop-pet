"""桌面窗口、鼠标手势、菜单、狗叫音效和状态展示。"""

from __future__ import annotations

import math
import random
import sys
import time
from pathlib import Path

from PySide6.QtCore import QPoint, QPointF, QRectF, Qt, QTimer, QUrl
from PySide6.QtGui import (
    QAction,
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
    QDialog,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QMenu,
    QProgressBar,
    QPushButton,
    QSystemTrayIcon,
    QVBoxLayout,
    QWidget,
)

from dog_animation import DogAnimator
from pet_settings import MAX_PET_SIZE, MIN_PET_SIZE, PetSettingsStore
from pet_state_machine import IdleAction, PetState, PetStateMachine
from pet_stats import PetStats, StatsStore
from water_reminder import ReminderStore, WaterReminderController


APP_NAME = "豆豆 - 交互桌面小狗"
WINDOW_SIZE = 240  # 绘制逻辑坐标；实际窗口可按比例缩放
# 真实犬吠录音：Mixkit "Dog barking twice"，Mixkit Free SFX License。
# https://mixkit.co/free-sound-effects/dog/ （资源 177，已转换为 16 位 PCM）
BARK_SOUND = "assets/dog_bark.wav"


def resource_path(relative: str) -> Path:
    """同时支持源码目录和 PyInstaller 单文件解压目录。"""
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    return base / relative


def create_dog_icon() -> QIcon:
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
        close_button = QPushButton("知道啦")
        close_button.clicked.connect(self.accept)
        layout.addWidget(close_button)
        self.refresh()

    def refresh(self):
        self.state_label.setText(f"当前状态：{self.pet.machine.state.value}")
        for name, bar in self.bars.items():
            value = round(getattr(self.pet.stats, name))
            bar.setValue(value)
            self.value_labels[name].setText(f"{value} / 100")
        self.hint_label.setText("提示：来回抚摸可提升好感度；投喂可恢复饱食度；睡觉可恢复精力。")


class PetWindow(QWidget):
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
        self.machine = PetStateMachine(sleep_after=sleep_after)
        self.animator = DogAnimator(self.machine.state)
        self.sound_enabled = True
        self.bark_effect: QSoundEffect | None = None

        self.setWindowTitle(APP_NAME)
        self.setWindowIcon(create_dog_icon())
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
        self._save_elapsed = 0.0
        # 只响应小狗自身窗口的 enter/leave，不轮询全局鼠标位置。
        self._cursor_near = False
        self._direction = random.choice((-1, 1))
        self._exact_x = 0.0
        self._exact_y = 0.0
        self._landing = False
        self._drop_velocity = 0.0
        self._bubble_text = ""
        self._bubble_remaining = 0.0
        self._reminder_active = False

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
        self.reminders = WaterReminderController(self, store=reminder_store)
        self.reminders.set_enabled(self.reminder_action.isChecked())
        self.reminders.reminder_started.connect(self._on_reminder_started)
        self.reminders.reminder_acknowledged.connect(self._on_reminder_acknowledged)
        self.reminders.reminder_repeat.connect(self._on_reminder_repeat)

        self.timer = QTimer(self)
        self.timer.setInterval(40)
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
        self.sound_action = QAction("狗叫声音", self, checkable=True, checked=True)
        self.sound_action.triggered.connect(self.set_sound_enabled)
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
        menu.addSeparator()
        menu.addAction(self.sound_action)
        menu.addAction(self.reminder_action)
        menu.addAction(self.sleep_action)
        menu.addAction(self.top_action)
        menu.addSeparator()
        menu.addAction(quit_action)
        return menu

    def _build_tray(self) -> QSystemTrayIcon:
        tray = QSystemTrayIcon(create_dog_icon(), self)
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
        area = self.current_screen_area()
        self._landing = False
        self._drop_velocity = 0.0
        self._set_position(
            area.right() - self.width() - 24,
            area.bottom() - self.height() + 1,
        )
        self.show_bubble("主人，我回到右下角啦～")

    def bark(self):
        """只播放本地狗叫，不使用任何人声语音或联网服务。"""
        if not self.sound_enabled:
            return
        if self.bark_effect is None:
            self.bark_effect = QSoundEffect(self)
            self.bark_effect.setSource(QUrl.fromLocalFile(str(resource_path(BARK_SOUND))))
            self.bark_effect.setLoopCount(1)
            self.bark_effect.setVolume(0.75)
        self.bark_effect.stop()
        self.bark_effect.play()

    def set_sound_enabled(self, enabled: bool):
        self.sound_enabled = bool(enabled)
        self.sound_action.setChecked(self.sound_enabled)
        if not enabled and self.bark_effect is not None:
            self.bark_effect.stop()
        self.show_bubble("主人，狗叫声音开啦～" if enabled else "狗叫声音已关闭")
        if enabled:
            self.bark()

    def set_reminder_enabled(self, enabled: bool):
        """右键开关整点提醒，选择会保存到下次启动。"""
        enabled = bool(enabled)
        was_active = self._reminder_active
        self.reminders.set_enabled(enabled)
        self.reminder_action.setChecked(enabled)
        self.settings_store.save_reminder_enabled(enabled)
        if not enabled and was_active:
            self._reminder_active = False
            self._landing = True
            self._drop_velocity = 0.0
        self.show_bubble("整点喝水提醒已开启" if enabled else "整点喝水提醒已关闭")

    def _on_reminder_started(self, slot: str):
        self._reminder_active = True
        self._landing = False
        self.machine.wake()
        self.machine.request_walk()
        self.show_bubble("主人，该喝水休息啦！", 5.0)
        self._place_reminder_dialog()
        self.bark()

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
        self._reminder_active = False
        self._landing = True
        self._drop_velocity = 0.0
        self._respond("主人真棒，休息好再继续～")

    def _on_reminder_repeat(self):
        self.show_bubble("主人，还没确认喝水休息哦～", 5.0)
        self._place_reminder_dialog()
        self.bark()

    def show_bubble(self, text: str, seconds: float = 2.4):
        self._bubble_text = text
        self._bubble_remaining = seconds
        self.update()

    def _on_notification(self, text: str):
        self.show_bubble(text)
        self.bark()

    def greet(self):
        self.machine.on_pat()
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

    def _create_command_dialog(self) -> QInputDialog:
        """创建可定位的指令窗口，而不是使用系统自动居中的静态弹窗。"""
        dialog = QInputDialog(self)
        dialog.setWindowTitle("指挥豆豆")
        dialog.setLabelText(
            "坐下 / 伸懒腰 / 散步 / 停下 / 睡觉 / 叫醒\n"
            "回到右下角 / 投喂 / 叫一个 / 你好"
        )
        dialog.setInputMode(QInputDialog.InputMode.TextInput)
        dialog.setTextValue("")
        dialog.setMinimumWidth(380)
        self._place_dialog_near_pet(dialog)
        return dialog

    def open_command_dialog(self):
        dialog = self._create_command_dialog()
        accepted = dialog.exec()
        text = dialog.textValue()
        if accepted and text.strip():
            self.execute_command(text)

    def execute_command(self, command: str) -> bool:
        text = command.strip().replace("豆豆", "").strip(" ，。！!,.~～")
        if not text:
            return False
        if "坐下" in text or text == "坐":
            self.machine.request_idle_action(IdleAction.SIT)
            self._respond("主人，我坐好啦！")
        elif "伸懒腰" in text:
            self.machine.request_idle_action(IdleAction.STRETCH)
            self._respond("主人，看我伸个懒腰！")
        elif any(word in text for word in ("散步", "走走")):
            self.machine.request_walk()
            self._respond("主人，去散步啦！")
        elif any(word in text for word in ("停下", "别动", "站住")):
            self.machine.request_idle_action(IdleAction.REST)
            self._respond("主人，我不动啦！")
        elif "睡觉" in text or "晚安" in text:
            self.machine.request_sleep()
        elif any(word in text for word in ("叫醒", "起床", "醒醒")):
            self.machine.wake()
        elif any(word in text for word in ("回到右下角", "回右下角", "回到角落", "回来")):
            self.return_to_corner()
            self.bark()
        elif any(word in text for word in ("投喂", "吃饭", "吃东西")):
            self.feed("狗粮", 28.0)
        elif any(word in text for word in ("叫一个", "汪汪", "说话", "你好", "在吗")):
            self.pat()
            self._respond("主人！汪汪！")
        else:
            self._respond("主人，这个我还没学会")
            return False
        return True

    def _respond(self, text: str):
        self.show_bubble(text)
        self.bark()

    # ---------- 数值行为 ----------
    def pat(self, continuous: bool = False):
        if self.machine.state == PetState.SLEEP:
            self.show_bubble("Zzz… 双击叫醒我")
            return
        self.machine.on_pat()
        self.stats.adjust(
            affection=1.0 if continuous else 0.4,
            mood=4.0 if continuous else 2.0,
        )
        self.animator.emit_hearts(6 if continuous else 3)
        message = random.choice(("主人，好舒服呀～", "主人，再摸一下～", "豆豆最喜欢主人～"))
        self.show_bubble(message)
        if not continuous:
            self.bark()
        self._save_elapsed = 8.0  # 重要互动后尽快落盘

    def feed(self, food: str = "狗粮", amount: float = 28.0):
        self.stats.adjust(satiety=amount, mood=7.0, energy=3.0, affection=1.2)
        self.machine.on_feed()
        self.animator.show_food(food)
        self.animator.emit_hearts(5)
        self._respond(f"主人，{food}真好吃！")
        self.store.save(self.stats)

    def show_status(self):
        dialog = StatusDialog(self)
        self._place_dialog_near_pet(dialog)
        dialog.exec()

    def toggle_sleep(self):
        if not self.machine.wake():
            self.machine.request_sleep()

    def save_stats(self):
        self.store.save(self.stats)

    # ---------- 状态、运动与自动保存 ----------
    def _on_state_changed(self, old_state: PetState, new_state: PetState):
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
        self.animator.idle_action = self.machine.idle_action
        self.animator.happy_reason = self.machine.happy_reason
        self._bubble_remaining = max(0.0, self._bubble_remaining - dt)

        if self._reminder_active:
            self.machine.register_interaction()
        self.machine.update(dt, self.stats)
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
        self.update()

    def _update_movement(self, dt: float):
        state = self.machine.state
        area = self.current_screen_area()
        bottom = area.bottom() - self.height() + 1
        x, y = self._exact_x, self._exact_y

        if self._reminder_active:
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
            else:
                x, y = target_x, target_y
                if self.machine.state == PetState.WALK:
                    self.machine.transition(PetState.IDLE)
                    self.machine.idle_action = IdleAction.SIT
            self._set_position(x, y)
            return

        if self._landing:
            self._drop_velocity += 900 * dt
            y += self._drop_velocity * dt
            if y >= bottom:
                y = bottom
                self._landing = False
                self._drop_velocity = 0.0
                self.animator.emit_hearts(2)
        elif state == PetState.WALK:
            x += self._direction * 55 * dt
        elif state == PetState.IDLE and self.machine.idle_action == IdleAction.PACE:
            x += self._direction * 12 * dt

        # 普通状态保留拖拽后的高度；只有 _landing（提醒结束）才执行重力落地。
        min_x, max_x = area.left(), area.right() - self.width() + 1
        if x <= min_x:
            x = min_x
            self._direction = 1
        elif x >= max_x:
            x = max_x
            self._direction = -1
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
                self._set_position(target.x(), target.y())
            event.accept()
            return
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
            self._stroke_direction = direction
        self._stroke_last_pos = QPointF(position)
        if self._stroke_reversals >= 2 and self._stroke_distance >= 70 and now - self._last_pet_time > 1.5:
            self._last_pet_time = now
            self.pat(continuous=True)
            self._stroke_last_pos = None

    def mouseReleaseEvent(self, event: QMouseEvent):
        if event.button() == Qt.MouseButton.LeftButton:
            self.setCursor(Qt.CursorShape.OpenHandCursor)
            if self._double_clicked:
                self._double_clicked = False
            elif self._was_dragged:
                self.machine.on_drag_end()
                # 松手后停留在当前位置，不再强制掉回桌面底部。
                self._landing = False
                self._drop_velocity = 0.0
            else:
                self.pat()
            self._was_dragged = False
            event.accept()
        else:
            super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event: QMouseEvent):
        if event.button() == Qt.MouseButton.LeftButton:
            self._double_clicked = True
            if not self.machine.wake():
                self.pat()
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
        self._cursor_near = False
        self._stroke_last_pos = None
        super().leaveEvent(event)

    def contextMenuEvent(self, event):
        self.sleep_action.setText("叫醒豆豆" if self.machine.state == PetState.SLEEP else "让豆豆睡觉")
        self.menu.exec(event.globalPos())

    # ---------- 绘制与退出 ----------
    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        scale = self.width() / WINDOW_SIZE
        painter.scale(scale, scale)
        self.animator.paint(painter, self._cursor_near, self._direction)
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

    def closeEvent(self, event):
        self.save_stats()
        self.reminders.shutdown()
        if self.bark_effect is not None:
            self.bark_effect.stop()
        event.accept()

    def quit_app(self):
        self.save_stats()
        self.reminders.shutdown()
        if self.bark_effect is not None:
            self.bark_effect.stop()
        self.tray.hide()
        QApplication.instance().quit()
