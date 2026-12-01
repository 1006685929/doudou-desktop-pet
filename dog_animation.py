"""QPainter 小狗动画层：负责姿态、帧动画、状态过渡和特效。"""

from __future__ import annotations

import math
import random

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QFont, QPainter, QPainterPath, QPen, QPolygonF

from pet_state_machine import IdleAction, PetState


class DogAnimator:
    TRANSITION_SECONDS = 0.28

    def __init__(self, initial_state: PetState):
        self.time = 0.0
        self.state = initial_state
        self.previous_state = None
        self.transition_elapsed = self.TRANSITION_SECONDS
        self.idle_action = IdleAction.REST
        self.happy_reason = "pat"
        self.food_name = ""
        self.food_elapsed = 10.0
        self.hearts: list[dict[str, float]] = []
        self.random = random.Random()

    def set_state(self, state: PetState) -> None:
        if state == self.state:
            return
        self.previous_state = self.state
        self.state = state
        self.transition_elapsed = 0.0

    def advance(self, dt: float) -> None:
        self.time += dt
        self.transition_elapsed = min(self.TRANSITION_SECONDS, self.transition_elapsed + dt)
        self.food_elapsed += dt
        for heart in self.hearts:
            heart["life"] -= dt * 0.75
            heart["y"] -= dt * 28
            heart["x"] += math.sin(self.time * 5) * dt * heart["drift"]
        self.hearts = [heart for heart in self.hearts if heart["life"] > 0]

    def emit_hearts(self, count: int = 5) -> None:
        for index in range(count):
            self.hearts.append({
                "x": 88.0 + index * 14,
                "y": 90.0 - abs(2 - index) * 6,
                "life": 1.0,
                "drift": self.random.uniform(-16, 16),
            })

    def show_food(self, name: str) -> None:
        self.food_name = name
        self.food_elapsed = 0.0

    @staticmethod
    def _heart_path(x: float, y: float, size: float) -> QPainterPath:
        path = QPainterPath(QPointF(x, y + size * 0.32))
        path.cubicTo(x - size * 0.65, y - size * 0.15, x - size * 0.55, y - size * 0.75, x, y - size * 0.35)
        path.cubicTo(x + size * 0.55, y - size * 0.75, x + size * 0.65, y - size * 0.15, x, y + size * 0.32)
        return path

    def paint(self, painter: QPainter, mouse_near: bool, direction: int) -> None:
        """旧姿态与新姿态交叉淡化，避免状态切换时突然换图。"""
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
        self._draw_effects(painter)

    def _draw_dog(self, painter: QPainter, state: PetState, mouse_near: bool, direction: int) -> None:
        painter.save()
        outline_color = QColor("#513B31")
        golden = QColor("#D9A05B")
        light_golden = QColor("#EDBD78")
        cream = QColor("#FFF0D2")
        ear_brown = QColor("#815236")
        outline = QPen(outline_color, 3.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)

        lying = state == PetState.SLEEP
        sitting = state == PetState.HUNGRY or (state == PetState.IDLE and self.idle_action == IdleAction.SIT)
        stretching = state == PetState.IDLE and self.idle_action == IdleAction.STRETCH
        pacing = state == PetState.IDLE and self.idle_action == IdleAction.PACE
        walking = state == PetState.WALK or pacing
        happy = state == PetState.HAPPY
        enjoying = happy and self.happy_reason == "pat"

        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(65, 45, 35, 28))
        painter.drawEllipse(QRectF(48, 204, 144, 17))

        speed = 10
        bob = math.sin(self.time * speed) * (3 if walking else 0.8)
        if lying:
            bob = 18 + math.sin(self.time * 2) * 1.2
        elif happy:
            bob = -abs(math.sin(self.time * 8)) * 12
        elif state == PetState.DRAG:
            bob = -5
        painter.translate(0, bob)
        if state == PetState.DRAG:
            painter.translate(120, 120)
            painter.rotate(math.sin(self.time * 5) * 4)
            painter.translate(-120, -120)
        elif state == PetState.WALK:
            painter.translate(120, 120)
            painter.rotate(direction * 1.8)
            painter.translate(-120, -120)

        # 尾巴：指针位于小狗身上或开心时加速摇摆。
        fast_wag = mouse_near or happy
        tail_wave = math.sin(self.time * (15 if fast_wag else 5)) * (18 if fast_wag else 10)
        tail = QPainterPath(QPointF(162, 174 if lying else 166))
        tail.cubicTo(209, 174, 212 + tail_wave, 128, 187 + tail_wave, 116)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(outline_color, 24, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        painter.drawPath(tail)
        painter.setPen(QPen(golden, 16, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        painter.drawPath(tail)

        # 身体姿态。
        painter.setPen(outline)
        painter.setBrush(QBrush(golden))
        if lying:
            painter.drawEllipse(QRectF(56, 138, 126, 63))
        elif stretching:
            painter.drawRoundedRect(QRectF(52, 125, 140, 76), 35, 35)
        elif sitting:
            painter.drawRoundedRect(QRectF(69, 104, 102, 102), 43, 43)
        else:
            painter.drawEllipse(QRectF(65, 104, 110, 101))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QBrush(cream))
        if not lying and not stretching:
            painter.drawEllipse(QRectF(88, 133, 64, 63))

        # 步行帧：两条腿按正弦相位交替；伸懒腰时前爪向前伸。
        step = math.sin(self.time * speed) * (9 if walking else 0)
        paw_y = 181 if lying else (181 if stretching else 174)
        painter.setPen(outline)
        painter.setBrush(QBrush(light_golden))
        left_paw_x = 45 if stretching else (68 if lying else 75)
        right_paw_x = 130 if lying else 126
        painter.drawRoundedRect(QRectF(left_paw_x, paw_y + max(0, step), 42, 29), 15, 15)
        painter.drawRoundedRect(QRectF(right_paw_x, paw_y + max(0, -step), 42, 29), 15, 15)
        painter.setPen(QPen(outline_color, 2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        for x in (left_paw_x + 14, left_paw_x + 27):
            painter.drawLine(QPointF(x, 194), QPointF(x, 200))
        for x in (right_paw_x + 13, right_paw_x + 26):
            painter.drawLine(QPointF(x, 194), QPointF(x, 200))

        # 鼠标靠近时抬头，睡觉时低头；伸懒腰时头部向前倾。
        head_drop = 24 if lying else (14 if stretching else (-4 if mouse_near else 0))
        head_shift = -13 if stretching else 0
        painter.save()
        painter.translate(head_shift, head_drop)
        painter.setPen(outline)
        painter.setBrush(QBrush(ear_brown))
        left_ear = QPainterPath(QPointF(61, 58))
        left_ear.cubicTo(34, 45, 27, 74, 33, 111)
        left_ear.cubicTo(37, 143, 61, 139, 70, 111)
        left_ear.cubicTo(75, 88, 76, 67, 61, 58)
        painter.drawPath(left_ear)
        right_ear = QPainterPath(QPointF(179, 58))
        right_ear.cubicTo(206, 45, 213, 74, 207, 111)
        right_ear.cubicTo(203, 143, 179, 139, 170, 111)
        right_ear.cubicTo(165, 88, 164, 67, 179, 58)
        painter.drawPath(right_ear)

        painter.setPen(outline)
        painter.setBrush(QBrush(golden))
        painter.drawEllipse(QRectF(45, 42, 150, 128))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QBrush(cream))
        blaze = QPainterPath(QPointF(108, 48))
        blaze.cubicTo(113, 69, 105, 80, 111, 100)
        blaze.lineTo(129, 100)
        blaze.cubicTo(135, 80, 127, 69, 132, 48)
        blaze.closeSubpath()
        painter.drawPath(blaze)
        painter.setBrush(QColor(129, 82, 54, 110))
        painter.drawEllipse(QRectF(63, 76, 49, 49))

        # 眯眼享受、睡觉和眨眼共用弯月眼帧。
        blink = (self.time % 4.2) > 4.02
        if lying or enjoying or blink:
            painter.setPen(QPen(outline_color, 4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            left_eye = QPainterPath(QPointF(75, 99))
            left_eye.quadTo(88, 110 if not enjoying else 106, 101, 99)
            right_eye = QPainterPath(QPointF(139, 99))
            right_eye.quadTo(152, 110 if not enjoying else 106, 165, 99)
            painter.drawPath(left_eye)
            painter.drawPath(right_eye)
        else:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QBrush(QColor("#40332F")))
            painter.drawEllipse(QRectF(78, 88, 20, 23))
            painter.drawEllipse(QRectF(142, 88, 20, 23))
            painter.setBrush(QBrush(Qt.GlobalColor.white))
            painter.drawEllipse(QRectF(83, 92, 6, 7))
            painter.drawEllipse(QRectF(147, 92, 6, 7))

        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QBrush(cream))
        painter.drawEllipse(QRectF(72, 105, 96, 57))
        painter.setBrush(QColor(242, 137, 137, 75))
        painter.drawEllipse(QRectF(58, 115, 27, 14))
        painter.drawEllipse(QRectF(155, 115, 27, 14))
        painter.setBrush(QBrush(QColor("#382E2A")))
        painter.drawRoundedRect(QRectF(108, 115, 24, 17), 8, 8)
        painter.setBrush(QBrush(Qt.GlobalColor.white))
        painter.drawEllipse(QRectF(113, 118, 6, 4))
        painter.setPen(QPen(outline_color, 2.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        painter.drawLine(QPointF(120, 131), QPointF(120, 136))
        mouth_left = QPainterPath(QPointF(120, 136))
        mouth_left.quadTo(114, 145, 105, 138)
        mouth_right = QPainterPath(QPointF(120, 136))
        mouth_right.quadTo(126, 145, 135, 138)
        painter.drawPath(mouth_left)
        painter.drawPath(mouth_right)
        if (happy or walking or state == PetState.HUNGRY) and not lying:
            painter.setPen(QPen(outline_color, 2))
            painter.setBrush(QBrush(QColor("#ED8C98")))
            painter.drawRoundedRect(QRectF(112, 139, 17, 22), 7, 9)
            painter.drawLine(QPointF(120.5, 148), QPointF(120.5, 157))

        painter.setPen(QPen(outline_color, 2.5))
        painter.setBrush(QBrush(QColor("#D95F59")))
        painter.drawRoundedRect(QRectF(77, 153, 86, 15), 6, 6)
        painter.setBrush(QBrush(QColor("#F5C44F")))
        painter.drawEllipse(QRectF(111, 161, 19, 19))
        painter.restore()
        painter.restore()

    def _draw_effects(self, painter: QPainter) -> None:
        painter.save()
        if self.state == PetState.SLEEP:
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

        if self.food_elapsed < 1.1 and self.food_name:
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
