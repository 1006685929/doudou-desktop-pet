"""QPainter 小狗动画层：负责姿态、帧动画、状态过渡和特效。"""

from __future__ import annotations

import math
import random
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QFont, QPainter, QPainterPath, QPen, QPixmap

from pet_state_machine import HANDSHAKE_SECONDS, IdleAction, PetState


class DogAnimator:
    TRANSITION_SECONDS = 0.28
    BLINK_SECONDS = 0.20
    WAG_FRAMES = (0, 1, 0, 2)
    WAG_FRAME_SECONDS = 0.13
    STROKE_HOLD_SECONDS = 0.48
    PET_GLANCE_SECONDS = 0.10
    IDLE_TILT_SECONDS = 0.8
    IDLE_YAWN_FRAME_SECONDS = 0.19
    IDLE_YAWN_FRAMES = (0, 1, 1, 1, 2, 2)
    WALK_PIXELS_PER_FRAME = 5.5
    PACE_PIXELS_PER_FRAME = 3.2
    POSE_FRAME_SECONDS = 0.13
    SETTLE_SECONDS = POSE_FRAME_SECONDS * 4
    STRETCH_FRAMES = (0, 1, 2, 3, 3, 3, 3, 2, 1, 0)
    HANDSHAKE_FRAMES = (0, 1, 2, 3, 2, 3, 2, 1, 0)
    # 测量每格中角色轮廓，统一居中和脚底高度。
    ACTION_BOUNDS = (
        ((57, 27, 290, 297), (52, 30, 287, 297), (56, 45, 287, 297), (51, 43, 278, 298)),
        ((54, 28, 283, 282), (54, 37, 285, 281), (38, 62, 273, 276), (10, 95, 300, 266)),
        ((33, 22, 299, 264), (29, 37, 297, 265), (25, 36, 287, 265), (20, 24, 291, 267)),
        ((52, 20, 288, 294), (48, 15, 282, 294), (39, 14, 275, 294), (33, 10, 268, 294)),
    )

    COMMAND_BOUNDS = (
        ((95, 88, 382, 352), (70, 133, 366, 352), (63, 92, 353, 352)),
        ((77, 54, 369, 332), (41, 70, 359, 334), (55, 59, 354, 333)),
        ((91, 40, 350, 346), (78, 33, 336, 347), (66, 37, 329, 347)),
    )
    COMMAND_CLIPS = {
        "feed": (0, 0.0, 0.19, (0, 1, 2, 1, 2)),
        "bark": (1, 0.0, 0.13, (0, 1, 1, 2)),
        "wake": (2, SETTLE_SECONDS, 0.23, (0, 1, 1, 2)),
    }

    def __init__(self, initial_state: PetState, skin: str = "original"):
        self.time = 0.0
        self.walk_phase = 0.0
        self.walk_direction = 1
        self.walking_to_stop = False
        self.drag_tilt = 0.0
        self._drag_impulse = 0.0
        self.state = initial_state
        self.previous_state = None
        self.transition_elapsed = self.TRANSITION_SECONDS
        self._idle_action = IdleAction.REST
        self._returning_from_handshake = False
        self._rising_from_sit = False
        self.idle_elapsed = 0.0
        self.happy_reason = "pat"
        self.pet_reaction_started: float | None = None
        self.stroke_until = 0.0
        self.pet_lids = 0.0
        self._pet_wag_elapsed = 0.0
        self._pet_lean = 1.0
        self.pet_pose_row = 1
        self.command_clip: tuple[str, float] | None = None
        self.food_name = ""
        self.food_elapsed = 10.0
        self.hearts: list[dict[str, float]] = []
        self.random = random.Random()
        self._blink_delay = self.random.uniform(3.0, 7.0)
        self._wag_elapsed = 0.0
        self._idle_gesture_delay = self.random.uniform(18.0, 32.0)
        self._idle_yawning = False
        self.skin = ""
        if not self.set_skin(skin):
            self.set_skin("original")

    def set_skin(self, skin: str) -> bool:
        if skin == self.skin:
            return True
        asset_dir = Path(__file__).resolve().parent / "assets"
        if skin == "bulldog":
            return self._load_bulldog(asset_dir / "bulldog")
        if skin != "original":
            return False

        self.sprites = [
            QPixmap(str(asset_dir / f"doudou_pose_{index}.png"))
            for index in range(9)
        ]
        walk_sheet = QPixmap(str(asset_dir / "doudou_walk_cycle.png"))
        self.walk_frames = []
        if not walk_sheet.isNull():
            for row in range(2):
                for column in range(4):
                    x = column * walk_sheet.width() // 4
                    y = row * walk_sheet.height() // 2
                    self.walk_frames.append(walk_sheet.copy(x, y, 440, 440))
        self.action_sheet = QPixmap(str(asset_dir / "doudou_action_sequences.png"))
        self.command_sheet = QPixmap(str(asset_dir / "doudou_command_sequences.png"))
        self.wag_sheets = (
            QPixmap(str(asset_dir / "doudou_tail_wag.png")),
            QPixmap(str(asset_dir / "doudou_tail_wag_sit.png")),
        )
        self.blink_sheet = QPixmap(str(asset_dir / "doudou_blink_cycle.png"))
        self.skin = skin
        return True

    @staticmethod
    def _atlas_cell(atlas: QPixmap, columns: int, rows: int, column: int, row: int) -> QRectF:
        width = atlas.width() // columns
        height = atlas.height() // rows
        return QRectF(column * width, row * height, width, height)

    def _load_bulldog(self, asset_dir: Path) -> bool:
        poses, walk, actions, commands, idle = (
            QPixmap(str(asset_dir / f"{name}.png"))
            for name in ("poses", "walk", "actions", "commands", "idle")
        )
        if any(sheet.isNull() for sheet in (poses, walk, actions, commands, idle)):
            return False
        self.sprites = [
            poses.copy(self._atlas_cell(poses, 3, 3, column, row).toRect())
            for row in range(3) for column in range(3)
        ]
        self.walk_frames = [
            walk.copy(self._atlas_cell(walk, 4, 2, column, row).toRect())
            for row in range(2) for column in range(4)
        ]
        self.action_sheet = actions
        self.command_sheet = commands
        self.wag_sheets = (idle, idle)
        self.blink_sheet = idle
        self.skin = "bulldog"
        return True

    @property
    def idle_action(self) -> IdleAction:
        return self._idle_action

    @idle_action.setter
    def idle_action(self, action: IdleAction) -> None:
        if action != self._idle_action:
            self._rising_from_sit = (
                self.state == PetState.IDLE and self._idle_action == IdleAction.SIT
                and action == IdleAction.REST
            )
            self._returning_from_handshake = (
                self._idle_action == IdleAction.HANDSHAKE and action == IdleAction.SIT
            )
            self._idle_action = action

    def set_state(self, state: PetState) -> None:
        if state == self.state:
            return
        self.previous_state = self.state
        self.state = state
        if self._idle_gesture_delay <= 0:
            self._idle_gesture_delay = self.random.uniform(18.0, 32.0)
            self._idle_yawning = False
        self._rising_from_sit = False
        self.command_clip = None
        if state != PetState.HAPPY:
            self.pet_reaction_started = None
            self.stroke_until = 0.0
            self.pet_lids = 0.0
        self.transition_elapsed = 0.0
        if state != PetState.DRAG:
            self._drag_impulse = 0.0
        if state not in (PetState.WALK, PetState.IDLE):
            self.walking_to_stop = False

    def advance(self, dt: float) -> None:
        self.time += dt
        self.transition_elapsed += dt
        if self._can_blink():
            self._blink_delay -= dt
            self._advance_idle_gesture(dt)
            wag_period = len(self.WAG_FRAMES) * self.WAG_FRAME_SECONDS
            self._wag_elapsed = (self._wag_elapsed + dt) % wag_period
        elif self._blink_delay <= 0:
            self._blink_delay = self.random.uniform(3.0, 7.0)
        if self._blink_delay <= -self.BLINK_SECONDS:
            self._blink_delay = self.random.uniform(3.0, 7.0)
        lids_target = 0.0
        if self.state == PetState.HAPPY and self.happy_reason == "pat" and self.pet_reaction_started is not None:
            elapsed = self.time - self.pet_reaction_started
            stroking = self.time < self.stroke_until
            if elapsed >= self.PET_GLANCE_SECONDS and (stroking or elapsed < 0.33):
                lids_target = 2.0 if stroking else 1.0
            speed = 1.0 + 0.75 * max(self.pet_lids / 2, float(stroking))
            self._pet_wag_elapsed += speed * dt
        lid_step = dt / (0.11 if lids_target > self.pet_lids else 0.18)
        self.pet_lids += max(-lid_step, min(lid_step, lids_target - self.pet_lids))
        self.drag_tilt += (self._drag_impulse - self.drag_tilt) * -math.expm1(-18 * dt)
        self._drag_impulse *= math.exp(-11 * dt)
        self.food_elapsed += dt
        for heart in self.hearts:
            heart["life"] -= dt * 0.75
            heart["y"] -= dt * 28
            heart["x"] += math.sin(self.time * 5) * dt * heart["drift"]
        self.hearts = [heart for heart in self.hearts if heart["life"] > 0]

    def _advance_idle_gesture(self, dt: float) -> None:
        remaining = self._idle_gesture_delay
        self._idle_gesture_delay -= dt
        if self._idle_gesture_delay <= 0 < remaining:
            self._idle_yawning = (
                self.idle_action == IdleAction.SIT
                and not self.command_sheet.isNull()
                and self.random.random() < 0.5
            )

        duration = self.IDLE_TILT_SECONDS
        if self._idle_yawning:
            duration = self.IDLE_YAWN_FRAME_SECONDS * len(self.IDLE_YAWN_FRAMES)
        if self._idle_gesture_delay <= -duration:
            self._idle_gesture_delay = self.random.uniform(18.0, 32.0)
            self._idle_yawning = False

    def advance_walk(self, dx: float, *, pacing: bool) -> None:
        if dx == 0:
            return
        self.walk_direction = 1 if dx > 0 else -1
        step = self.PACE_PIXELS_PER_FRAME if pacing else self.WALK_PIXELS_PER_FRAME
        self.walk_phase += abs(dx) / step

    def follow_drag(self, dx: float) -> None:
        if dx:
            self._drag_impulse = max(-12.0, min(12.0, dx * 0.45))

    def start_tail_wag(self) -> None:
        self.command_clip = None
        self._wag_elapsed = 0.0

    def start_command_action(self, action: str) -> None:
        self.command_clip = (action, self.time)

    def start_pet_reaction(self, *, continuous: bool = False, lean: float = 1.0) -> None:
        self.command_clip = None
        self.happy_reason = "pat"
        if self.pet_reaction_started is None:
            self.pet_pose_row = int(
                self.previous_state != PetState.IDLE or self.idle_action != IdleAction.REST
            )
        if not continuous or self.pet_reaction_started is None:
            self.pet_reaction_started = self.time
            self._pet_wag_elapsed = self._wag_elapsed
            self._pet_lean = lean
        if continuous:
            self.stroke_until = self.time + self.STROKE_HOLD_SECONDS

    def continue_stroking(self) -> None:
        if self.state == PetState.HAPPY and self.happy_reason == "pat" and self.time < self.stroke_until:
            self.stroke_until = self.time + self.STROKE_HOLD_SECONDS

    def end_stroking(self) -> None:
        self.stroke_until = 0.0

    def emit_hearts(self, count: int = 5, *, beside_face: bool = False) -> None:
        for index in range(count):
            if beside_face:
                x, y = (24.0, 216.0)[index % 2], 90.0 + (index // 2) * 20
            else:
                x, y = 88.0 + index * 14, 90.0 - abs(2 - index) * 6
            self.hearts.append({
                "x": x,
                "y": y,
                "life": 1.0,
                "drift": self.random.uniform(-16, 16),
            })

    def show_food(self, name: str) -> None:
        self.food_name = name
        self.food_elapsed = 0.0
        self.start_command_action("feed")

    @staticmethod
    def _heart_path(x: float, y: float, size: float) -> QPainterPath:
        path = QPainterPath(QPointF(x, y + size * 0.32))
        path.cubicTo(x - size * 0.65, y - size * 0.15, x - size * 0.55, y - size * 0.75, x, y - size * 0.35)
        path.cubicTo(x + size * 0.55, y - size * 0.75, x + size * 0.65, y - size * 0.15, x, y + size * 0.32)
        return path

    def paint(
        self, painter: QPainter, mouse_near: bool, direction: int, *, crouch: float = 0.0,
    ) -> None:
        """优先播放动作的中间姿势，其余状态之间短暂淡化。"""
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.save()
        if self.state == PetState.DRAG or self.previous_state == PetState.DRAG:
            painter.translate(120, 195)
            painter.rotate(self.drag_tilt)
            if self.state != PetState.DRAG:
                settle = min(1.0, self.transition_elapsed / 0.26)
                compression = 0.055 * math.sin(math.pi * settle)
                painter.scale(1 + compression / 2, 1 - compression)
            painter.translate(-120, -195)

        if crouch:
            painter.translate(120, 211)
            painter.scale(1 + 0.06 * crouch, 1 - 0.17 * crouch)
            painter.translate(-120, -211)
            self._draw_dog(painter, PetState.WALK, mouse_near, direction)
        else:
            self._draw_pose(painter, mouse_near, direction)
        painter.restore()
        self._draw_effects(painter)

    def _draw_pose(self, painter: QPainter, mouse_near: bool, direction: int) -> None:
        if (self._draw_command_action(painter) or self._draw_pet_reaction(painter)
                or self._draw_idle_yawn(painter) or self._draw_tail_wag(painter)
                or self._draw_idle_blink(painter)):
            return
        if not self.walking_to_stop and self._draw_action_sequence(painter):
            return

        if self.walking_to_stop:
            self._draw_dog(painter, PetState.WALK, mouse_near, direction)
            return

        progress = min(1.0, self.transition_elapsed / self.TRANSITION_SECONDS)
        eased = 1.0 - (1.0 - progress) ** 3
        if self.previous_state is not None and progress < 1.0:
            painter.save()
            painter.setOpacity(1.0 - eased)
            self._draw_dog(painter, self.previous_state, mouse_near, direction)
            painter.restore()
            painter.save()
            painter.setOpacity(eased)
            self._draw_dog(painter, self.state, mouse_near, direction)
            painter.restore()
        else:
            self.previous_state = None
            self._draw_dog(painter, self.state, mouse_near, direction)

    def _can_blink(self) -> bool:
        return (
            self.state == PetState.IDLE
            and self.idle_action in (IdleAction.REST, IdleAction.SIT)
            and not self.walking_to_stop
            and self.command_clip is None
            and self.transition_elapsed >= self.SETTLE_SECONDS
            and (self.previous_state != PetState.SLEEP or self.transition_elapsed >= 2 * self.SETTLE_SECONDS)
            and (
                (self.idle_action != IdleAction.SIT and not self._rising_from_sit)
                or self.idle_elapsed >= self.SETTLE_SECONDS
            )
        )

    def _draw_pet_reaction(self, painter: QPainter) -> bool:
        if (self.state != PetState.HAPPY or self.happy_reason != "pat"
                or self.pet_reaction_started is None or self.blink_sheet.isNull()):
            return False
        elapsed = self.time - self.pet_reaction_started
        lift = 5 * math.sin(math.pi * min(1.0, elapsed / 0.26))
        nuzzle = self._pet_lean * self.pet_lids / 2
        eyelid_frame = round(self.pet_lids)
        painter.save()
        painter.translate(120 + 5 * nuzzle, 195)
        painter.rotate(7 * nuzzle)
        painter.translate(-120, -195)
        if not self._draw_wag_frame(
            painter, sitting=bool(self.pet_pose_row), elapsed=self._pet_wag_elapsed,
            eyelid_frame=eyelid_frame, lift=lift,
        ):
            self._draw_eye_frame(painter, row=self.pet_pose_row, frame=eyelid_frame, lift=lift)
        painter.restore()
        return True

    def idle_wag_frame(self) -> tuple[IdleAction, int, int] | None:
        if not self._can_blink() or self.walking_to_stop or self.hearts or self._idle_gesture_delay <= 0.0:
            return None
        if self.wag_sheets[int(self.idle_action == IdleAction.SIT)].isNull():
            return None
        return self.idle_action, self._wag_frame_index(self._wag_elapsed), self._blink_frame()

    def _wag_frame_index(self, elapsed: float) -> int:
        step = int(elapsed / self.WAG_FRAME_SECONDS) % len(self.WAG_FRAMES)
        return self.WAG_FRAMES[step]

    def _draw_idle_yawn(self, painter: QPainter) -> bool:
        if (not self._idle_yawning or self.idle_action != IdleAction.SIT
                or not self._can_blink() or self.walking_to_stop):
            return False
        elapsed = -self._idle_gesture_delay
        index = min(int(elapsed / self.IDLE_YAWN_FRAME_SECONDS), len(self.IDLE_YAWN_FRAMES) - 1)
        self._draw_command_frame(painter, row=2, frame=self.IDLE_YAWN_FRAMES[index], scale=0.55)
        return True

    def _draw_tail_wag(self, painter: QPainter) -> bool:
        if not self._can_blink():
            return False
        painter.save()
        if self._idle_gesture_delay < 0.0 and not self._idle_yawning:
            tilt = math.sin(-math.pi * self._idle_gesture_delay / self.IDLE_TILT_SECONDS)
            painter.translate(120, 195)
            painter.rotate(-5 * tilt)
            painter.translate(-120, -195)
        drawn = self._draw_wag_frame(
            painter, sitting=self.idle_action == IdleAction.SIT,
            elapsed=self._wag_elapsed, eyelid_frame=self._blink_frame(),
        )
        painter.restore()
        return drawn

    def _draw_wag_frame(
        self, painter: QPainter, *, sitting: bool, elapsed: float, eyelid_frame: int,
        lift: float = 0.0,
    ) -> bool:
        sheet = self.wag_sheets[int(sitting)]
        if sheet.isNull():
            return False
        frame = self._wag_frame_index(elapsed)
        if self.skin == "bulldog":
            source = self._atlas_cell(sheet, 9, 2, 3 * eyelid_frame + frame, int(sitting))
            target = QRectF(0, -lift, 240, 240)
            painter.drawPixmap(target, sheet, source)
            return True
        width = sheet.width() // 3
        floor = sheet.height() * (389 if sitting else 410) / 450
        scale = 216 / width
        source = QRectF(frame * width, 0, width, sheet.height())
        target = QRectF(12, 211 - floor * scale - lift, 216, sheet.height() * scale)
        painter.drawPixmap(target, sheet, source)
        if eyelid_frame and not self.blink_sheet.isNull():
            self._draw_wag_eyelids(painter, target, scale, sitting, eyelid_frame)
        return True

    def _draw_wag_eyelids(
        self, painter: QPainter, sprite: QRectF, scale: float, sitting: bool, frame: int,
    ) -> None:
        # The eye patches use the blink sheet's fur and eyelids, registered to the wag sheet.
        for blink_x, wag_x, wag_y in ((178, 158, 114), (286, 250, 110)):
            source = QRectF(512 * frame + blink_x, 512 * int(sitting) + 129, 70, 73)
            target = QRectF(sprite.x() + wag_x * scale, sprite.y() + wag_y * scale,
                            61 * scale, 64 * scale)
            mask = QPainterPath()
            mask.addEllipse(target)
            painter.save()
            painter.setClipPath(mask, Qt.ClipOperation.IntersectClip)
            painter.drawPixmap(target, self.blink_sheet, source)
            painter.restore()

    def _blink_frame(self) -> int:
        elapsed = -self._blink_delay
        if 0 <= elapsed < self.BLINK_SECONDS:
            return 2 if 0.06 <= elapsed < 0.14 else 1
        return 0

    def _draw_idle_blink(self, painter: QPainter) -> bool:
        if self.blink_sheet.isNull() or not self._can_blink():
            return False
        self._draw_eye_frame(painter, row=int(self.idle_action == IdleAction.SIT), frame=self._blink_frame())
        return True

    def _draw_eye_frame(self, painter: QPainter, *, row: int, frame: int, lift: float = 0.0) -> None:
        bottom = 443 if row else 466
        source = QRectF(frame * 512 + 72, row * 512 + 30, 373, bottom - 26)
        scale = 0.43
        width, height = source.width() * scale, source.height() * scale
        breath = (1 - math.cos(self.time * 2.8)) * 0.8
        target = QRectF(120 - width / 2, 213 - height - breath - lift, width, height + breath + lift)
        painter.drawPixmap(target, self.blink_sheet, source)

    def _draw_command_action(self, painter: QPainter) -> bool:
        if self.command_clip is None or self.command_sheet.isNull():
            return False
        action, started = self.command_clip
        row, delay, frame_seconds, frames = self.COMMAND_CLIPS[action]
        elapsed = self.time - started - delay
        if elapsed < 0:
            return False

        index = int(elapsed / frame_seconds)
        if index >= len(frames) and action == "wake":
            self.command_clip = None
            return False
        # 开心状态结束前定格在动作的收势图，避免跳回通用跳跃姿势。
        frame = frames[min(index, len(frames) - 1)]
        self._draw_command_frame(painter, row=row, frame=frame, mirror=action == "bark" and self.skin == "original")
        return True

    def _draw_command_frame(
        self, painter: QPainter, *, row: int, frame: int, mirror: bool = False, scale: float = 0.60,
    ) -> None:
        if self.skin == "bulldog":
            source = self._atlas_cell(self.command_sheet, 3, 3, frame, row)
            painter.drawPixmap(QRectF(0, 0, 240, 240), self.command_sheet, source)
            return
        left, top, right, bottom = self.COMMAND_BOUNDS[row][frame]
        x = frame * self.command_sheet.width() // 3
        y = row * self.command_sheet.height() // 3
        source = QRectF(x + left - 4, y + top - 4, right - left + 8, bottom - top + 8)
        width, height = source.width() * scale, source.height() * scale
        target = QRectF(120 - width / 2, 213 - height, width, height)
        painter.save()
        if mirror:
            painter.translate(2 * target.center().x(), 0)
            painter.scale(-1, 1)
        painter.drawPixmap(target, self.command_sheet, source)
        painter.restore()

    def _draw_action_sequence(self, painter: QPainter) -> bool:
        if self.action_sheet.isNull():
            return False

        elapsed = self.transition_elapsed
        step = int(elapsed / self.POSE_FRAME_SECONDS)
        if self.state == PetState.SLEEP:
            row, frame = 1, min(3, step)
        elif self.previous_state == PetState.SLEEP and step < 4 and self.state != PetState.DRAG:
            row, frame = 1, 3 - step
        elif self.state == PetState.IDLE and self.idle_action == IdleAction.REST:
            row, frame = 0, 0
            if self.previous_state == PetState.SLEEP and step < 8:
                frame = max(0, 7 - step)
            elif self._rising_from_sit:
                frame = max(0, 3 - int(self.idle_elapsed / self.POSE_FRAME_SECONDS))
        elif self.state == PetState.IDLE and self.idle_action == IdleAction.SIT:
            row, frame = 0, min(3, int(self.idle_elapsed / self.POSE_FRAME_SECONDS))
            if self._returning_from_handshake:
                frame = 3
        elif self.state == PetState.IDLE and self.idle_action == IdleAction.HANDSHAKE:
            row = 3
            step = int(self.idle_elapsed * len(self.HANDSHAKE_FRAMES) / HANDSHAKE_SECONDS)
            frame = self.HANDSHAKE_FRAMES[min(step, len(self.HANDSHAKE_FRAMES) - 1)]
        elif self.state == PetState.IDLE and self.idle_action == IdleAction.STRETCH:
            row = 2
            step = int(self.idle_elapsed / self.POSE_FRAME_SECONDS)
            frame = self.STRETCH_FRAMES[min(step, len(self.STRETCH_FRAMES) - 1)]
        else:
            return False

        if self.skin == "bulldog":
            source = self._atlas_cell(self.action_sheet, 4, 4, frame, row)
            target = QRectF(0, 0, 240, 240)
            if self.state == PetState.SLEEP and elapsed >= self.SETTLE_SECONDS:
                breath = 1 - math.cos((elapsed - self.SETTLE_SECONDS) * 2.5)
                target.adjust(-0.3 * breath, -1.4 * breath, 0.3 * breath, 0)
            painter.drawPixmap(target, self.action_sheet, source)
            return True
        left, top, right, bottom = self.ACTION_BOUNDS[row][frame]
        cell_x = frame * self.action_sheet.width() // 4
        cell_y = row * self.action_sheet.height() // 4
        padding = 4
        source = QRectF(cell_x + left - padding, cell_y + top - padding,
                        right - left + padding * 2, bottom - top + padding * 2)
        scale = 0.70
        width, height = source.width() * scale, source.height() * scale
        target = QRectF(120 - width / 2, 211 - height + padding * scale, width, height)
        if self.state == PetState.SLEEP and elapsed >= self.SETTLE_SECONDS:
            breath = (1 - math.cos((elapsed - self.SETTLE_SECONDS) * 2.5)) * 1.4
            target.adjust(-breath * 0.3, -breath, breath * 0.3, 0)
        elif self.state == PetState.IDLE and self.idle_action in (IdleAction.REST, IdleAction.SIT):
            breath = (1 - math.cos(self.time * 2.8)) * 0.8
            target.adjust(0, -breath, 0, 0)
        painter.drawPixmap(target, self.action_sheet, source)
        return True

    def _draw_dog(self, painter: QPainter, state: PetState, mouse_near: bool, direction: int) -> None:
        pacing = state == PetState.IDLE and self.idle_action == IdleAction.PACE
        walking = state == PetState.WALK or pacing
        if walking:
            pose = 2
        elif state == PetState.SLEEP:
            pose = 4
        elif state == PetState.HAPPY:
            pose = 3
        elif state == PetState.HUNGRY:
            pose = 7
        elif state == PetState.DRAG:
            pose = 8
        elif self.idle_action == IdleAction.HANDSHAKE:
            pose = 6
        elif self.idle_action == IdleAction.STRETCH:
            pose = 5
        elif self.idle_action == IdleAction.SIT:
            pose = 1
        else:
            pose = 1

        sprite = self.sprites[pose]
        target = QRectF(0, 0, 240, 240) if self.skin == "bulldog" else QRectF(13, 13, 214, 214)
        if walking and self.walk_frames:
            frame = int(self.walk_phase) % len(self.walk_frames)
            sprite = self.walk_frames[frame]
            if self.skin == "original":
                target = QRectF(2, 8, 236, 236)
        elif state == PetState.HAPPY:
            elapsed = self.transition_elapsed
            hop = min(1.0, elapsed / 0.65)
            target.translate(0, -48 * hop * (1 - hop))
            squash = 4 * math.sin(math.pi * min(1.0, max(0.0, elapsed - 0.58) / 0.2))
            target.adjust(-squash * 0.55, squash, squash * 0.55, 0)
        elif state == PetState.HUNGRY:
            breath = (1 - math.cos(self.time * 3)) * 1.3
            target.adjust(-breath * 0.3, -breath, breath * 0.3, 0)
        elif state == PetState.DRAG:
            target.translate(0, -4)
        elif state == PetState.SLEEP:
            target.translate(0, math.sin(self.time * 2) * 2)
        elif self.idle_action == IdleAction.HANDSHAKE:
            target.translate(0, math.sin(self.idle_elapsed * 9) * 2)
        if sprite.isNull():
            return
        painter.save()
        facing = self.walk_direction if walking else direction
        greeting = state == PetState.HAPPY and self.happy_reason == "greet"
        mirrored = greeting or (facing < 0 and (walking or state == PetState.DRAG))
        if self.skin == "bulldog":
            mirrored = facing > 0 and (walking or state == PetState.DRAG)
        if mirrored:
            painter.translate(240, 0)
            painter.scale(-1, 1)
        painter.drawPixmap(target, sprite, QRectF(sprite.rect()))
        painter.restore()

    def _draw_effects(self, painter: QPainter) -> None:
        painter.save()
        if self.state == PetState.SLEEP and self.transition_elapsed >= self.SETTLE_SECONDS:
            painter.setFont(QFont("Microsoft YaHei UI", 15, QFont.Weight.Bold))
            for index, (x, y) in enumerate(((163, 62), (183, 39), (200, 18))):
                color = QColor("#8D7BB8")
                color.setAlpha(170 + int(60 * math.sin(self.time * 2 + index)))
                painter.setPen(color)
                painter.drawText(QPointF(x, y - (self.time * 8 + index * 5) % 12), "Z" if index == 0 else "z")

        if self.state == PetState.HUNGRY:
            # 想象气泡里画一根骨头，明确表达“想吃东西”。
            painter.setPen(QPen(QColor("#B69B87"), 1.5))
            painter.setBrush(QColor(255, 253, 249, 235))
            painter.drawEllipse(QRectF(164, 15, 62, 43))
            painter.drawEllipse(QRectF(153, 55, 13, 13))
            painter.drawEllipse(QRectF(145, 69, 8, 8))
            painter.setPen(QPen(QColor("#A77B50"), 4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            painter.drawLine(QPointF(179, 39), QPointF(209, 29))
            painter.setBrush(QBrush(QColor("#D9B58A")))
            for x, y in ((176, 36), (179, 44), (210, 25), (214, 33)):
                painter.drawEllipse(QRectF(x - 5, y - 5, 10, 10))

        for heart in self.hearts:
            color = QColor("#EF7D91")
            color.setAlphaF(max(0.0, heart["life"]))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QBrush(color))
            painter.drawPath(self._heart_path(heart["x"], heart["y"], 17 * heart["life"] + 5))

        if self.command_sheet.isNull() and self.food_elapsed < 1.1 and self.food_name:
            progress = min(1.0, self.food_elapsed / 0.75)
            y = 12 + progress * 105
            painter.setOpacity(1.0 - max(0.0, self.food_elapsed - 0.8) / 0.3)
            painter.setPen(QPen(QColor("#8B5E3C"), 2))
            painter.setBrush(QBrush(QColor("#F2C14E") if self.food_name == "饼干" else QColor("#C97947")))
            if self.food_name == "饼干":
                painter.drawEllipse(QRectF(108, y, 25, 25))
                painter.setBrush(QBrush(QColor("#8B5E3C")))
                painter.drawEllipse(QRectF(114, y + 6, 4, 4))
                painter.drawEllipse(QRectF(123, y + 14, 4, 4))
            else:
                painter.drawRoundedRect(QRectF(104, y + 5, 34, 18), 8, 8)
        painter.restore()
