"""桌面小狗状态机：只负责本地状态，不读取或追踪全局鼠标。"""

from __future__ import annotations

import random
from enum import Enum

from PySide6.QtCore import QObject, Signal

from pet_stats import PetStats


class PetState(str, Enum):
    IDLE = "Idle"
    WALK = "Walk"
    SLEEP = "Sleep"
    HUNGRY = "Hungry"
    HAPPY = "Happy"
    DRAG = "Drag"  # 交互优先级最高的附加状态


HANDSHAKE_SECONDS = 1.8


class IdleAction(str, Enum):
    PACE = "踱步"
    SIT = "坐下"
    STRETCH = "伸懒腰"
    HANDSHAKE = "握手"
    REST = "站立"


class PetStateMachine(QObject):
    state_changed = Signal(object, object)  # old_state, new_state
    notification = Signal(str)

    def __init__(
        self,
        sleep_after: float = 60.0,
        hungry_threshold: float = 25.0,
        seed: int | None = None,
    ):
        super().__init__()
        self.state = PetState.IDLE
        self.idle_action = IdleAction.REST
        self.state_elapsed = 0.0
        self.inactivity = 0.0
        self.sleep_after = sleep_after
        self.hungry_threshold = hungry_threshold
        self.happy_reason = "pat"
        self.idle_duration = 12.0
        self.walk_duration = 5.0
        self.random = random.Random(seed)

    def transition(self, new_state: PetState) -> bool:
        if new_state == self.state:
            return False
        old_state = self.state
        self.state = new_state
        self.state_elapsed = 0.0
        if new_state == PetState.IDLE:
            previous_action = self.idle_action
            self._choose_idle_action()
            if old_state == PetState.HAPPY and self.happy_reason == "pat" and previous_action in (
                IdleAction.REST, IdleAction.SIT,
            ):
                self.idle_action = previous_action
        elif new_state == PetState.WALK:
            self.walk_duration = self.random.uniform(3.5, 7.0)
        self.state_changed.emit(old_state, new_state)
        return True

    def _choose_idle_action(self) -> None:
        # 大幅减少踱步占比；多数时间坐下或安静站立，避免频繁打扰主人。
        self.idle_action = self.random.choices(
            [IdleAction.PACE, IdleAction.SIT, IdleAction.STRETCH, IdleAction.REST],
            weights=[6, 34, 14, 46],
            k=1,
        )[0]
        self.idle_duration = self.random.uniform(10.0, 18.0)

    def register_interaction(self) -> None:
        self.inactivity = 0.0

    def on_pat(self, *, greeting: bool = False) -> None:
        self.register_interaction()
        self.happy_reason = "greet" if greeting else "pat"
        self.transition(PetState.HAPPY)
        self.state_elapsed = 0.0

    def on_feed(self) -> None:
        self.register_interaction()
        self.happy_reason = "feed"
        self.transition(PetState.HAPPY)

    def on_drag_start(self) -> None:
        self.register_interaction()
        self.transition(PetState.DRAG)

    def on_drag_end(self) -> None:
        self.register_interaction()
        self.transition(PetState.IDLE)

    def wake(self) -> bool:
        self.register_interaction()
        if self.state == PetState.SLEEP:
            self.transition(PetState.IDLE)
            self.notification.emit("主人，我醒啦～")
            return True
        return False

    def request_sleep(self) -> None:
        self.register_interaction()
        self.transition(PetState.SLEEP)
        self.notification.emit("主人，晚安…")

    def request_walk(self) -> None:
        self.register_interaction()
        self.transition(PetState.WALK)

    def request_idle_action(self, action: IdleAction) -> None:
        self.register_interaction()
        self.transition(PetState.IDLE)
        self.idle_action = action
        self.state_elapsed = 0.0
        self.idle_duration = 3600.0

    def update(self, dt: float, stats: PetStats) -> None:
        """只根据时间和数值推进状态，不包含跟随或无聊打扰逻辑。"""
        dt = max(0.0, min(dt, 0.2))
        self.state_elapsed += dt
        self.inactivity += dt

        if self.state == PetState.DRAG:
            self.inactivity = 0.0
            return
        if self.state == PetState.HAPPY:
            if self.state_elapsed >= 2.4:
                self.transition(PetState.IDLE)
            return
        if self.state == PetState.SLEEP:
            return

        if self.state == PetState.IDLE and self.idle_action == IdleAction.HANDSHAKE:
            if self.state_elapsed >= HANDSHAKE_SECONDS:
                self.request_idle_action(IdleAction.SIT)
            return

        # 保留 60 秒无交互睡眠；不再有 30 秒无聊状态。
        if stats.energy <= 3.0 or self.inactivity >= self.sleep_after:
            self.transition(PetState.SLEEP)
            self.notification.emit("主人，我困了，先睡一会儿…")
            return

        if stats.satiety <= self.hungry_threshold:
            if self.state != PetState.HUNGRY:
                self.transition(PetState.HUNGRY)
                self.notification.emit("主人，我饿了，想吃东西…")
            return
        if self.state == PetState.HUNGRY:
            self.transition(PetState.IDLE)

        if self.state == PetState.WALK:
            if self.state_elapsed >= self.walk_duration:
                self.transition(PetState.IDLE)
            return

        if self.state == PetState.IDLE and self.state_elapsed >= self.idle_duration:
            # 仅 12% 的待机决策会进入随机游走；手动“散步”指令不受影响。
            if self.random.random() < 0.12:
                self.transition(PetState.WALK)
            else:
                self._choose_idle_action()
                self.state_elapsed = 0.0
