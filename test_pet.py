import json
import os
import tempfile
import unittest
import wave
from datetime import date, datetime, timedelta
from unittest.mock import Mock, patch
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QPointF, QRect, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QApplication, QDialog, QLabel, QLineEdit, QPushButton

from pet_growth import Growth, GrowthStore
from pet_settings import PetSettingsStore
from pet_state_machine import HANDSHAKE_SECONDS, IdleAction, PetState, PetStateMachine
from pet_stats import PetStats, StatsStore
from pet_window import BARK_SOUND, FEED_SOUND, LEVEL_SOUND, SLEEP_SOUND, WAKE_SOUND, WINDOW_SIZE, PetWindow, StatusDialog, resource_path
from water_reminder import (
    REMINDER_TEXT,
    ReminderHours,
    ReminderSchedule,
    ReminderStore,
    WaterReminderController,
    WaterReminderDialog,
)


class StatsTests(unittest.TestCase):
    def test_adjust_and_clamp(self):
        stats = PetStats(affection=99, satiety=2, energy=50, mood=50)
        stats.adjust(affection=5, satiety=-8, mood=3.5)
        self.assertEqual(stats.affection, 100)
        self.assertEqual(stats.satiety, 0)
        self.assertEqual(stats.mood, 53.5)

    def test_decay_and_sleep_recovery(self):
        stats = PetStats(satiety=80, energy=50, mood=70)
        stats.update(1.0, active=True)
        self.assertLess(stats.satiety, 80)
        self.assertLess(stats.energy, 50)
        energy = stats.energy
        stats.update(1.0, sleeping=True)
        self.assertGreater(stats.energy, energy)

    def test_json_persistence(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "stats.json"
            store = StatsStore(path)
            original = PetStats(affection=66, satiety=55, energy=77, mood=88)
            self.assertTrue(store.save(original))
            payload = json.loads(path.read_text(encoding="utf-8"))
            self.assertIn("updated_at", payload)
            loaded = store.load()
            for name in ("affection", "satiety", "energy", "mood"):
                self.assertAlmostEqual(getattr(loaded, name), getattr(original, name), delta=0.05)

    def test_corrupt_json_uses_defaults(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "stats.json"
            path.write_text("not-json", encoding="utf-8")
            stats = StatsStore(path).load()
            self.assertEqual(stats.affection, PetStats().affection)


class GrowthTests(unittest.TestCase):
    def test_age_uses_elapsed_calendar_days(self):
        adopted = date(2026, 1, 1)
        growth = Growth(adopted, adopted + timedelta(days=100), 0, 0, 0)
        self.assertEqual(growth.age, "1 岁 2 个月 2 天")
        self.assertEqual(growth.companion_day, 101)

    def test_daily_caps_and_level_persist_across_restarts(self):
        with tempfile.TemporaryDirectory() as root, patch("pet_growth.date") as clock:
            day = date(2026, 12, 1)
            clock.today.return_value = day
            clock.fromisoformat.side_effect = date.fromisoformat
            path = Path(root) / "growth.sqlite3"
            store = GrowthStore(path)
            for _ in range(12):
                store.record("pat")
            for _ in range(4):
                store.record("feed")
            self.assertEqual(store.growth.xp, 19)
            self.assertEqual(store.growth.pets, 12)

            clock.today.return_value = day + timedelta(days=1)
            store = GrowthStore(path)
            self.assertEqual(store.growth.adopted, day)
            for _ in range(8):
                store.record("pat")
            self.assertEqual(store.record("feed"), (3, True))
            self.assertEqual(GrowthStore(path).growth.level, 2)
            self.assertIn(("2026-12-02", "升到 Lv. 2"), GrowthStore(path).growth.milestones)
            self.assertIn(("2026-12-02", "解锁握手"), GrowthStore(path).read_journal().milestones)

    def test_journal_shows_empty_days_and_keeps_older_milestones(self):
        with tempfile.TemporaryDirectory() as root, patch("pet_growth.date") as clock:
            adoption = date(2026, 11, 20)
            clock.today.return_value = adoption
            clock.fromisoformat.side_effect = date.fromisoformat
            path = Path(root) / "growth.sqlite3"
            store = GrowthStore(path)
            store.record("feed", earns_xp=False)

            today = adoption + timedelta(days=10)
            clock.today.return_value = today
            store = GrowthStore(path)
            store.record("pat")
            journal = store.read_journal()
            self.assertEqual(len(journal.days), 7)
            self.assertEqual((journal.days[0].day, journal.days[0].pets, journal.days[0].xp), (today, 1, 1))
            self.assertEqual((journal.days[1].pets, journal.days[1].feeds, journal.days[1].xp), (0, 0, 0))
            self.assertIn((adoption.isoformat(), "首次投喂"), journal.milestones)


class StateMachineTests(unittest.TestCase):
    def setUp(self):
        self.stats = PetStats()
        self.machine = PetStateMachine(sleep_after=60, seed=7)

    def test_no_boredom_interruption_at_thirty_seconds(self):
        self.machine.inactivity = 29.95
        self.machine.update(0.1, self.stats)
        self.assertNotEqual(self.machine.state, PetState.SLEEP)
        self.assertGreater(self.machine.inactivity, 30)
        self.assertFalse(hasattr(PetState, "BORED"))
        self.assertFalse(hasattr(PetState, "FOLLOW"))

    def test_sleep_and_double_click_wake_command(self):
        self.machine.inactivity = 59.95
        self.machine.update(0.1, self.stats)
        self.assertEqual(self.machine.state, PetState.SLEEP)
        self.assertTrue(self.machine.wake())
        self.assertEqual(self.machine.state, PetState.IDLE)

    def test_hungry_and_feed(self):
        self.stats.satiety = 20
        self.machine.update(0.1, self.stats)
        self.assertEqual(self.machine.state, PetState.HUNGRY)
        self.stats.satiety = 70
        self.machine.on_feed()
        self.assertEqual(self.machine.state, PetState.HAPPY)

    def test_drag_has_priority(self):
        self.machine.on_drag_start()
        self.machine.inactivity = 100
        self.machine.update(0.1, self.stats)
        self.assertEqual(self.machine.state, PetState.DRAG)
        self.machine.on_drag_end()
        self.assertEqual(self.machine.state, PetState.IDLE)

    def test_random_movement_is_less_frequent(self):
        machine = PetStateMachine(sleep_after=9999, seed=7)
        walk_entries = 0
        for _ in range(300):  # 模拟 60 秒，期间不应反复进入 Walk。
            previous = machine.state
            machine.update(0.2, self.stats)
            if machine.state == PetState.WALK and previous != PetState.WALK:
                walk_entries += 1
        self.assertLessEqual(walk_entries, 2)
        self.assertGreaterEqual(machine.idle_duration, 10.0)
        machine.request_walk()  # 手动指令仍然立即可用。
        self.assertEqual(machine.state, PetState.WALK)


class ReminderScheduleTests(unittest.TestCase):
    def test_every_hour_from_nine_to_eighteen(self):
        for hour in range(9, 19):
            previous = datetime(2026, 12, 1, hour - 1, 59, 59)
            now = datetime(2026, 12, 1, hour, 0, 0)
            with self.subTest(hour=hour):
                self.assertEqual(ReminderSchedule.due_slot(now, previous), ReminderSchedule.slot_for(now))

    def test_outside_hours_and_non_hour_are_silent(self):
        self.assertIsNone(ReminderSchedule.due_slot(datetime(2026, 12, 1, 8, 59), None))
        self.assertIsNone(ReminderSchedule.due_slot(datetime(2026, 12, 1, 19, 0), None))
        self.assertIsNone(
            ReminderSchedule.due_slot(
                datetime(2026, 12, 1, 10, 30),
                datetime(2026, 12, 1, 10, 29, 59),
            )
        )
        self.assertIsNone(ReminderSchedule.due_slot(datetime(2026, 12, 1, 9, 1), None))

    def test_acknowledged_slot_does_not_repeat(self):
        now = datetime(2026, 12, 1, 12, 0, 5)
        previous = datetime(2026, 12, 1, 12, 0, 1)
        slot = ReminderSchedule.slot_for(now)
        self.assertIsNone(ReminderSchedule.due_slot(now, previous, slot))

    def test_wakeup_catches_up_current_hour_only(self):
        previous = datetime(2026, 12, 1, 8, 55)
        now = datetime(2026, 12, 1, 10, 25)
        self.assertEqual(ReminderSchedule.due_slot(now, previous), "2026-12-01T10:00")


class ReminderDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)

    def test_close_and_escape_cannot_dismiss(self):
        dialog = WaterReminderDialog("2026-12-01T09:00")
        dialog.repeat_timer.stop()
        dialog.show_reminder()
        self.app.processEvents()
        dialog.reject()
        self.assertTrue(dialog.isVisible())
        self.assertFalse(dialog.close())
        self.assertTrue(dialog.isVisible())
        dialog.confirm()
        self.app.processEvents()
        self.assertFalse(dialog.isVisible())
        self.assertFalse(dialog.repeat_timer.isActive())

    def test_repeat_and_confirmation_persistence(self):
        with tempfile.TemporaryDirectory() as directory:
            store = ReminderStore(Path(directory) / "reminders.json")
            controller = WaterReminderController(store=store)
            controller.timer.stop()
            repeated = []
            acknowledged = []
            controller.reminder_repeat.connect(lambda: repeated.append(True))
            controller.reminder_acknowledged.connect(acknowledged.append)
            controller.show_reminder("2026-12-01T09:00")
            controller.dialog.repeat_reminder()
            self.assertEqual(repeated, [True])
            self.assertTrue(controller.dialog.isVisible())
            controller.dialog.confirm_button.click()
            self.assertEqual(acknowledged, ["2026-12-01T09:00"])
            self.assertEqual(store.load_last_acknowledged(), "2026-12-01T09:00")
            controller.shutdown()

    def test_disabled_controller_never_schedules(self):
        fixed = datetime(2026, 12, 1, 9, 0, 0)
        with tempfile.TemporaryDirectory() as directory:
            store = ReminderStore(Path(directory) / "reminders.json")
            controller = WaterReminderController(store=store, now_provider=lambda: fixed)
            controller.set_enabled(False)
            controller.check_now()
            self.assertIsNone(controller.dialog)
            self.assertFalse(controller.timer.isActive())
            controller.set_enabled(True)
            controller.check_now()
            self.assertTrue(controller.dialog.isVisible())
            controller.set_enabled(False)
            self.assertFalse(controller.dialog.isVisible())
            self.assertEqual(store.load_last_acknowledged(), "")
            controller.shutdown()

    def test_snooze_stops_repeat_and_reopens_same_slot_at_deadline(self):
        with tempfile.TemporaryDirectory() as root:
            now = datetime(2026, 12, 1, 9)
            store = ReminderStore(Path(root) / "reminders.json")
            controller = WaterReminderController(store=store, now_provider=lambda: now)
            self.addCleanup(self.app.sendPostedEvents, None, QEvent.Type.DeferredDelete)
            self.addCleanup(controller.deleteLater)
            self.addCleanup(controller.shutdown)
            controller.check_now()
            slot = controller.current_slot
            controller.dialog.snoozed.emit(5)
            self.assertFalse(controller.dialog.isVisible())
            self.assertFalse(controller.dialog.repeat_timer.isActive())
            self.assertEqual(store.load_last_acknowledged(), "")
            now += timedelta(minutes=4)
            controller.check_now()
            self.assertIsNone(controller.current_slot)
            now += timedelta(minutes=1)
            controller.check_now()
            self.assertEqual(controller.current_slot, slot)
            self.assertTrue(controller.dialog.isVisible())
            controller.dialog.confirm()
            self.assertEqual(store.load_last_acknowledged(), slot)

    def test_reminder_content_is_text(self):
        dialog = WaterReminderDialog("test")
        self.assertIn(REMINDER_TEXT, [label.text() for label in dialog.findChildren(QLabel)])


class SettingsTests(unittest.TestCase):
    def test_size_is_clamped_and_persistent(self):
        with tempfile.TemporaryDirectory() as directory:
            store = PetSettingsStore(Path(directory) / "settings.json")
            self.assertTrue(store.save_pet_size(320))
            self.assertEqual(store.load_pet_size(), 320)
            store.save_pet_size(9999)
            self.assertEqual(store.load_pet_size(), 480)

    def test_reminder_setting_is_persistent_and_preserves_size(self):
        with tempfile.TemporaryDirectory() as directory:
            store = PetSettingsStore(Path(directory) / "settings.json")
            self.assertTrue(store.load_reminder_enabled())
            store.save_pet_size(320)
            store.save_reminder_enabled(False)
            self.assertFalse(store.load_reminder_enabled())
            self.assertEqual(store.load_pet_size(), 320)
            store.save_pet_size(240)
            self.assertFalse(store.load_reminder_enabled())

    def test_reminder_hours_persist_and_filter_weekdays(self):
        hours = ReminderHours(10, 16, (0, 1, 2, 3, 4))
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "settings.json"
            self.assertTrue(PetSettingsStore(path).save_reminder_hours(hours))
            self.assertEqual(PetSettingsStore(path).load_reminder_hours(), hours)
        self.assertIsNone(ReminderSchedule.due_slot(datetime(2026, 12, 5, 10), None, hours=hours))
        self.assertIsNone(ReminderSchedule.due_slot(datetime(2026, 12, 1, 9), None, hours=hours))
        self.assertEqual(
            ReminderSchedule.due_slot(datetime(2026, 12, 1, 10), None, hours=hours),
            "2026-12-01T10:00",
        )

    def test_bark_asset_is_valid_wave(self):
        path = resource_path("assets/dog_bark.wav")
        with wave.open(str(path), "rb") as sound:
            self.assertEqual(sound.getnchannels(), 1)
            self.assertEqual(sound.getsampwidth(), 2)
            self.assertGreater(sound.getnframes(), 1000)
            duration = sound.getnframes() / sound.getframerate()
            self.assertGreater(duration, 0.4)
            self.assertLess(duration, 0.9)

    def test_scene_assets_are_short_pcm_wave(self):
        for asset in (FEED_SOUND, WAKE_SOUND, LEVEL_SOUND, SLEEP_SOUND):
            with self.subTest(asset=asset), wave.open(str(resource_path(asset)), "rb") as sound:
                self.assertEqual((sound.getnchannels(), sound.getsampwidth()), (1, 2))
                self.assertLess(sound.getnframes() / sound.getframerate(), 2)
                self.assertTrue(any(sound.readframes(sound.getnframes())))


class WindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        root = Path(self.temporary.name)
        store = StatsStore(root / "stats.json")
        reminders = ReminderStore(root / "reminders.json")
        settings = PetSettingsStore(root / "settings.json")
        settings.save_skin("original")
        self.pet = PetWindow(store, sleep_after=60, reminder_store=reminders, settings_store=settings)
        self.pet.timer.stop()
        self.pet.reminders.timer.stop()
        self.pet.sound_mode = "mute"
        self.pet.show()

    def tearDown(self):
        self.pet.timer.stop()
        self.pet.reminders.shutdown()
        self.pet.tray.hide()
        self.pet.close()
        self.pet.deleteLater()
        self.app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.app.processEvents()
        self.temporary.cleanup()

    def test_feed_changes_stats_and_persists(self):
        self.pet.stats.satiety = 30
        self.pet.feed("鸡腿", 42)
        self.assertEqual(self.pet.stats.satiety, 72)
        self.assertEqual(self.pet.machine.state, PetState.HAPPY)
        self.assertTrue(self.pet.store.path.exists())

    def test_bark_waits_for_audio_and_does_not_restart_playback(self):
        from PySide6.QtMultimedia import QSoundEffect

        effect = Mock(spec=QSoundEffect)
        effect.isPlaying.return_value = False
        effect.status.return_value = QSoundEffect.Status.Loading
        self.pet._effects[BARK_SOUND] = effect
        self.pet.sound_mode = "all"
        self.pet.bark()
        self.pet.bark()
        effect.play.assert_not_called()

        effect.status.return_value = QSoundEffect.Status.Ready
        self.pet._play_pending_sound()
        effect.play.assert_called_once()
        effect.isPlaying.return_value = True
        self.pet.bark()
        effect.play.assert_called_once()
        effect.stop.assert_not_called()

    def test_scene_audio_and_level_up_take_distinct_paths(self):
        with patch.object(self.pet, "play_sound") as play:
            self.pet.feed()
            play.assert_called_once_with(FEED_SOUND)
            play.reset_mock()
            self.pet.feed()
            play.assert_not_called()

            self.pet.machine.request_sleep()
            self.pet.machine.request_sleep()
            play.assert_called_once_with(SLEEP_SOUND)
            play.reset_mock()
            self.pet.execute_command("叫醒")
            play.assert_called_once_with(WAKE_SOUND)
            play.reset_mock()
            with patch.object(self.pet.growth_store, "record", return_value=(1, True)):
                self.pet.pat()
            play.assert_called_once_with(LEVEL_SOUND)

    def test_bark_command_plays_during_level_up(self):
        with (
            patch.object(self.pet.growth_store, "record", return_value=(1, True)),
            patch.object(self.pet, "play_sound") as play,
        ):
            self.assertTrue(self.pet.execute_command("叫一个"))
        play.assert_called_once_with(BARK_SOUND, reminder=False)
        self.assertEqual(self.pet.animator.command_clip[0], "bark")

    def test_reminder_only_and_mute_filter_sound(self):
        effect = Mock()
        from PySide6.QtMultimedia import QSoundEffect

        effect.status.return_value = QSoundEffect.Status.Ready
        self.pet._effects[BARK_SOUND] = effect
        self.pet.set_sound_mode("reminder")
        self.pet.bark()
        self.pet.play_sound(FEED_SOUND)
        effect.play.assert_not_called()
        self.pet.bark(reminder=True)
        effect.play.assert_called_once()
        self.assertEqual(self.pet.settings_store.load_sound_mode(), "reminder")
        self.pet.set_sound_mode("mute")
        effect.stop.assert_called_once()
        self.pet.bark(reminder=True)
        effect.play.assert_called_once()

    def test_interaction_feedback_and_full_pet(self):
        self.pet.pat()
        self.assertIn("好感度 +0.4", self.pet._bubble_text)
        self.assertEqual(self.pet.growth_store.growth.xp, 1)
        self.pet.stats.satiety = 95
        self.pet.feed()
        self.assertIn("饱食度 +5.0", self.pet._bubble_text)
        self.assertEqual(self.pet.growth_store.growth.xp, 4)
        self.pet.feed()
        self.assertIn("已经吃饱", self.pet._bubble_text)
        self.pet.stats.satiety = 99.5
        self.pet.feed()
        self.assertIn("饱食度 +0.5", self.pet._bubble_text)
        self.assertEqual(self.pet.growth_store.refresh().feeds, 3)
        self.assertEqual(self.pet.growth_store.growth.xp, 4)

    def test_continuous_stroke_is_petting(self):
        affection = self.pet.stats.affection
        for point in ((80, 100), (135, 100), (70, 100), (135, 100)):
            self.pet._track_stroke(QPointF(*point))
        self.assertAlmostEqual(self.pet.stats.affection, affection + 1.0)
        self.assertEqual(self.pet.machine.state, PetState.HAPPY)

    def test_stroking_closes_eyes_until_the_pointer_stops(self):
        animator = self.pet.animator
        self.pet.pat()
        animator.advance(0.06)
        self.assertEqual(animator.pet_lids, 0)
        animator.advance(0.16)
        self.assertEqual(animator.pet_lids, 1)
        animator.advance(0.30)
        self.assertEqual(animator.pet_lids, 0)
        self.pet.pat(continuous=True)
        animator.advance(0.25)
        self.assertEqual(animator.pet_lids, 2)
        animator.continue_stroking()
        animator.advance(0.35)
        self.assertEqual(animator.pet_lids, 2)
        animator.advance(0.20)
        self.assertGreater(animator.pet_lids, 0)
        self.assertLess(animator.pet_lids, 2)
        animator.advance(0.25)
        self.assertEqual(animator.pet_lids, 0)

    def test_petting_leans_toward_the_hand_and_returns_to_sitting(self):
        self.pet.execute_command("坐下")
        self.pet.tick()
        self.pet.pat(continuous=True, position=QPointF(40, 80))
        animator = self.pet.animator
        animator.advance(0.25)
        painter = Mock()
        animator._draw_pet_reaction(painter)
        painter.rotate.assert_called_once_with(-7.0)

        self.pet.machine.state_elapsed = 2.4
        self.pet.tick()
        self.assertEqual(self.pet.machine.state, PetState.IDLE)
        self.assertEqual(self.pet.machine.idle_action, IdleAction.SIT)

    def test_idle_tilt_draws_and_finishes(self):
        self.pet.machine.request_idle_action(IdleAction.REST)
        animator = self.pet.animator
        animator.advance(animator.SETTLE_SECONDS)
        animator._idle_gesture_delay = 0.1

        animator.advance(0.4)
        self.assertIsNone(animator.idle_wag_frame())
        painter = Mock()
        self.assertTrue(animator._draw_tail_wag(painter))
        self.assertLess(painter.rotate.call_args.args[0], 0)

        animator.advance(animator.IDLE_TILT_SECONDS)
        self.assertIsNotNone(animator.idle_wag_frame())

    def test_idle_yawn_animates_and_petting_interrupts_it(self):
        self.pet.machine.request_idle_action(IdleAction.SIT)
        animator = self.pet.animator
        animator.idle_action = IdleAction.SIT
        animator.idle_elapsed = animator.SETTLE_SECONDS
        animator.advance(animator.SETTLE_SECONDS)
        animator._idle_gesture_delay = 0.01
        with patch.object(animator.random, "random", return_value=0.0):
            animator.advance(0.04)

        painter = Mock()
        self.assertTrue(animator._draw_idle_yawn(painter))
        first_frame = painter.drawPixmap.call_args.args[2]
        animator.advance(animator.IDLE_YAWN_FRAME_SECONDS)
        self.assertTrue(animator._draw_idle_yawn(painter))
        self.assertNotEqual(painter.drawPixmap.call_args.args[2], first_frame)
        self.assertIsNone(animator.idle_wag_frame())

        self.pet.pat()
        self.assertFalse(animator._draw_idle_yawn(painter))
        self.assertTrue(animator._draw_pet_reaction(painter))

    def test_commands(self):
        self.assertTrue(self.pet.execute_command("坐下"))
        self.assertEqual(self.pet.machine.idle_action, IdleAction.SIT)
        self.assertTrue(self.pet.execute_command("散步"))
        self.assertEqual(self.pet.machine.state, PetState.WALK)
        self.assertTrue(self.pet.execute_command("睡觉"))
        self.assertEqual(self.pet.machine.state, PetState.SLEEP)
        self.assertTrue(self.pet.execute_command("叫醒"))
        self.assertEqual(self.pet.machine.state, PetState.IDLE)
        self.assertFalse(self.pet.execute_command("过来"))

    def test_return_to_corner_command(self):
        for command in ("回到右下角", "回右下角", "回来"):
            self.pet._set_position(100, 100)
            self.assertTrue(self.pet.execute_command(command))
            area = self.pet.current_screen_area()
            self.assertEqual(self.pet.x(), area.right() - self.pet.width() - 24)
            self.assertEqual(self.pet.y(), area.bottom() - self.pet.height() + 1)

    def test_return_to_corner_stops_walking(self):
        self.pet.machine.request_walk()
        self.pet.return_to_corner()
        corner = self.pet.pos()

        self.pet.tick()

        self.assertEqual(self.pet.machine.state, PetState.IDLE)
        self.assertEqual(self.pet.machine.idle_action, IdleAction.REST)
        self.assertEqual(self.pet.pos(), corner)
        self.assertEqual(self.pet._direction, -1)

    def test_idle_skips_identical_frames_and_repaints_on_tail_and_bubble_changes(self):
        self.pet.machine.request_idle_action(IdleAction.SIT)
        self.pet.animator.idle_action = IdleAction.SIT
        animator = self.pet.animator
        with (
            patch.object(self.pet, "update") as repaint,
            patch("pet_window.time.monotonic", return_value=self.pet._last_tick),
        ):
            animator.advance(animator.SETTLE_SECONDS)
            self.pet.machine.state_elapsed = animator.SETTLE_SECONDS
            self.pet.tick()
            self.pet.tick()
            repaint.assert_called_once()

            animator.advance(animator.WAG_FRAME_SECONDS)
            self.pet.tick()
            self.assertEqual(repaint.call_count, 2)

            self.pet._bubble_text = "汪"
            self.pet._bubble_remaining = 0.002
            self.pet.tick()
            self.pet.tick()
            self.assertEqual(repaint.call_count, 4)

    def test_pet_returns_to_visible_area_when_screen_geometry_changes(self):
        self.pet._set_position(1900, 900)
        self.pet.machine.request_idle_action(IdleAction.REST)
        area = QRect(0, 0, 1280, 720)
        with patch.object(self.pet, "current_screen_area", return_value=area):
            self.pet.tick()
            self.assertTrue(area.contains(self.pet.frameGeometry()))
            self.pet.set_pet_size(320)
            self.assertTrue(area.contains(self.pet.frameGeometry()))
            self.pet.return_to_corner()
            self.assertEqual(self.pet.frameGeometry().bottom(), area.bottom())

    def test_settled_sleep_slows_refresh_until_wake(self):
        self.pet.machine.request_sleep()
        self.pet.tick()
        self.assertEqual(self.pet.timer.interval(), self.pet.ACTIVE_TICK_MS)

        self.pet.animator.advance(self.pet.animator.SETTLE_SECONDS)
        self.pet.tick()
        self.assertEqual(self.pet.timer.interval(), self.pet.SLEEP_TICK_MS)

        self.pet.wake()
        self.assertEqual(self.pet.timer.interval(), self.pet.ACTIVE_TICK_MS)

    def test_greeting_and_bark_draw_facing_left(self):
        animator = self.pet.animator
        painter = Mock()
        self.pet.greet()
        animator._draw_dog(painter, PetState.HAPPY, False, 1)
        painter.scale.assert_called_once_with(-1, 1)

        painter.reset_mock()
        self.pet.execute_command("叫一个")
        self.assertTrue(animator._draw_command_action(painter))
        painter.scale.assert_called_once_with(-1, 1)

    def test_petting_draws_wag_frames_with_closed_eyelids(self):
        animator = self.pet.animator
        for action in (IdleAction.REST, IdleAction.SIT):
            with self.subTest(action=action):
                self.pet.machine.request_idle_action(action)
                animator.idle_action = action
                self.pet.pat(continuous=True)
                animator.advance(0.2)
                painter = Mock()
                self.assertTrue(animator._draw_pet_reaction(painter))
                draws = painter.drawPixmap.call_args_list
                self.assertEqual(len(draws), 3)
                _, sheet, source = draws[0].args
                self.assertIs(sheet, animator.wag_sheets[int(action == IdleAction.SIT)])
                self.assertTrue(all(call.args[1] is animator.blink_sheet for call in draws[1:]))

                animator.advance(animator.WAG_FRAME_SECONDS / 1.75)
                painter.reset_mock()
                animator._draw_pet_reaction(painter)
                self.assertNotEqual(painter.drawPixmap.call_args_list[0].args[2], source)

    def test_dragged_pet_stays_where_released(self):
        area = self.pet.current_screen_area()
        target_x, target_y = area.left() + 180, area.top() + 120
        self.pet.machine.on_drag_start()
        self.pet._set_position(target_x, target_y)
        self.pet._was_dragged = True
        event = QMouseEvent(
            QEvent.Type.MouseButtonRelease,
            QPointF(20, 20),
            QPointF(target_x + 20, target_y + 20),
            Qt.MouseButton.LeftButton,
            Qt.MouseButton.NoButton,
            Qt.KeyboardModifier.NoModifier,
        )
        self.pet.mouseReleaseEvent(event)
        self.pet.machine.idle_action = IdleAction.REST
        self.pet._update_movement(2.0)
        self.assertEqual((self.pet.x(), self.pet.y()), (target_x, target_y))

    def test_manual_size_scaling_and_persistence(self):
        self.pet.set_pet_size(320)
        self.assertEqual(self.pet.size().width(), 320)
        self.assertEqual(self.pet.size().height(), 320)
        self.assertEqual(self.pet.settings_store.load_pet_size(), 320)
        area = self.pet.current_screen_area()
        self.assertEqual(self.pet.y(), area.bottom() - self.pet.height() + 1)
        self.assertFalse(self.pet.grab().isNull())

    def test_reminder_toggle_persists(self):
        self.pet.set_reminder_enabled(False)
        self.assertFalse(self.pet.reminders.enabled)
        self.assertFalse(self.pet.reminders.timer.isActive())
        self.assertFalse(self.pet.reminder_action.isChecked())
        self.assertFalse(self.pet.settings_store.load_reminder_enabled())
        self.pet.set_reminder_enabled(True)
        self.assertTrue(self.pet.reminders.enabled)
        self.assertTrue(self.pet.settings_store.load_reminder_enabled())

    def test_no_background_cursor_tracking_or_human_speech(self):
        self.assertFalse(hasattr(self.pet, "_last_cursor"))
        self.assertFalse(hasattr(self.pet, "_cursor_motion_remaining"))
        self.assertFalse(hasattr(self.pet, "tts"))
        self.pet.bark()
        self.assertEqual(self.pet._effects, {})
        self.pet.tick()  # 若仍在读取全局鼠标，这里会直接失败。

    def test_walk_reverses_at_screen_edge(self):
        area = self.pet.current_screen_area()
        self.pet.machine.transition(PetState.WALK)
        self.pet._direction = -1
        self.pet._set_position(area.left(), area.bottom() - self.pet.height() + 1)
        self.pet._update_movement(0.04)
        self.assertGreaterEqual(self.pet.x(), area.left())
        self.assertEqual(self.pet._direction, 1)

    def test_reminder_moves_pet_to_center_until_confirmed(self):
        area = self.pet.current_screen_area()
        origin = (area.left() + 20, area.top() + 30)
        self.pet._set_position(*origin)
        self.pet.reminders.show_reminder("2026-12-01T09:00")
        self.assertTrue(self.pet._reminder_active)
        self.assertFalse(self.pet.reminders.dialog.isVisible())
        area = self.pet.current_screen_area()
        self.pet._update_movement(2.0)
        expected_x = area.center().x() - self.pet.width() / 2
        expected_y = area.center().y() - self.pet.height() / 2
        self.assertAlmostEqual(self.pet._exact_x, expected_x)
        self.assertAlmostEqual(self.pet._exact_y, expected_y)
        self.assertTrue(self.pet.reminders.dialog.isVisible())
        self.pet.reminders.dialog.confirm()
        self.assertFalse(self.pet._reminder_active)
        self.assertEqual((self.pet.x(), self.pet.y()), origin)

    def test_skin_menu_preserves_state_and_persists_selection(self):
        self.pet.machine.request_sleep()
        self.pet.stats.affection = 63
        position = self.pet.pos()
        actions = {action.data(): action for action in self.pet.skin_actions.actions()}
        actions["bulldog"].trigger()
        self.assertEqual(self.pet.animator.skin, "bulldog")
        self.assertEqual(self.pet.settings_store.load_skin(), "bulldog")
        self.assertEqual(self.pet.machine.state, PetState.SLEEP)
        self.assertEqual(self.pet.stats.affection, 63)
        self.assertEqual(self.pet.pos(), position)
        self.assertTrue(actions["bulldog"].isChecked())

        actions["original"].trigger()
        self.assertEqual(self.pet.settings_store.load_skin(), "original")
        self.assertTrue(actions["original"].isChecked())

    def test_bulldog_has_all_action_art_and_faces_left_by_default(self):
        self.pet.set_skin("bulldog")
        animator = self.pet.animator
        self.assertEqual(animator.skin, "bulldog")
        self.assertTrue(all(not frame.isNull() for frame in animator.sprites + animator.walk_frames))
        for sheet in (animator.action_sheet, animator.command_sheet, *animator.wag_sheets):
            self.assertFalse(sheet.isNull())

        painter = Mock()
        self.pet.greet()
        animator._draw_dog(painter, PetState.HAPPY, False, 1)
        painter.scale.assert_not_called()

        self.pet.execute_command("叫一个")
        self.assertTrue(animator._draw_command_action(painter))
        painter.scale.assert_not_called()

        animator.walk_direction = 1
        animator._draw_dog(painter, PetState.WALK, False, 1)
        painter.scale.assert_called_once_with(-1, 1)
        painter.reset_mock()
        animator.walk_direction = -1
        animator._draw_dog(painter, PetState.WALK, False, -1)
        painter.scale.assert_not_called()

    def test_all_states_and_idle_actions_render(self):
        for state in PetState:
            self.pet.machine.transition(state)
            self.pet.animator.advance(0.1)
            self.assertFalse(self.pet.grab().isNull(), state.value)
        self.pet.machine.transition(PetState.IDLE)
        for action in IdleAction:
            self.pet.machine.idle_action = action
            self.pet.animator.idle_action = action
            self.pet.animator.advance(0.1)
            self.assertFalse(self.pet.grab().isNull(), action.value)
        output = Path(__file__).with_name("pet_preview.png")
        self.assertTrue(self.pet.grab().save(str(output)))

    def test_command_and_status_dialogs_are_above_pet_and_topmost(self):
        area = self.pet.current_screen_area()
        self.pet._set_position(
            area.right() - self.pet.width() - 24,
            area.bottom() - self.pet.height() + 1,
        )
        for dialog in (self.pet._create_command_dialog(), StatusDialog(self.pet)):
            with self.subTest(dialog=dialog.windowTitle()):
                if not dialog.windowTitle().startswith("指挥"):
                    self.pet._place_dialog_near_pet(dialog)
                dialog.show()
                self.app.processEvents()
                self.assertTrue(dialog.windowFlags() & Qt.WindowType.WindowStaysOnTopHint)
                self.assertLessEqual(dialog.y() + dialog.height(), self.pet.y() - 8)
                self.assertGreaterEqual(dialog.x(), area.left())
                self.assertLessEqual(dialog.x() + dialog.width(), area.right() + 1)
                dialog.close()

    def test_command_dialog_buttons_execute_without_typing(self):
        dialog = self.pet._create_command_dialog()
        self.assertIsNone(dialog.findChild(QLineEdit))
        buttons = {button.text(): button for button in dialog.findChildren(QPushButton)}
        self.assertEqual(set(buttons), {
            "坐下", "伸懒腰", "散步", "捡球", "睡觉",
            "回到右下角", "投喂", "叫一个", "握手 · Lv. 2 解锁", "摇尾巴", "关闭",
        })
        self.assertFalse(buttons["握手 · Lv. 2 解锁"].isEnabled())
        self.assertFalse(self.pet.execute_command("握手"))
        dialog.show()
        buttons["坐下"].click()
        self.assertEqual(self.pet.machine.idle_action, IdleAction.SIT)
        self.assertEqual(buttons["坐下"].text(), "站起来")
        buttons["坐下"].click()
        self.assertEqual(self.pet.machine.idle_action, IdleAction.REST)
        self.assertEqual(buttons["坐下"].text(), "坐下")
        self.assertEqual(dialog.result(), 0)
        self.assertTrue(dialog.isVisible())
        buttons["散步"].click()
        self.assertEqual(self.pet.machine.state, PetState.WALK)
        self.assertEqual(buttons["散步"].text(), "停止散步")
        buttons["散步"].click()
        self.assertEqual(self.pet.machine.state, PetState.IDLE)
        self.assertEqual(buttons["散步"].text(), "散步")
        self.pet.machine.request_sleep()
        self.assertEqual(buttons["睡觉"].text(), "叫醒")
        buttons["睡觉"].click()
        self.assertEqual(self.pet.machine.state, PetState.IDLE)
        self.assertEqual(buttons["睡觉"].text(), "睡觉")
        self.assertTrue(dialog.isVisible())
        buttons["关闭"].click()
        self.assertFalse(dialog.isVisible())

    def test_idle_ball_invitation_is_quiet_and_starts_fetch_when_clicked(self):
        self.pet.machine.request_idle_action(IdleAction.SIT)
        self.pet.machine.inactivity = self.pet.INVITE_AFTER_SECONDS
        self.pet._cursor_near = False
        self.pet.animator.advance(self.pet.animator.SETTLE_SECONDS)
        self.pet.machine.state_elapsed = self.pet.animator.SETTLE_SECONDS
        with patch.object(self.pet, "play_sound") as sound:
            self.pet.tick()
        sound.assert_not_called()
        self.assertEqual(self.pet._bubble_remaining, 0)
        self.assertFalse(self.pet._playable_ball()[2])
        self.pet.animator.advance(self.pet.INVITE_ROLL_SECONDS + 0.01)
        center, _, ready = self.pet._playable_ball()
        self.assertTrue(ready)
        point = center * (self.pet.width() / WINDOW_SIZE)
        event = QMouseEvent(
            QEvent.Type.MouseButtonRelease, point, QPointF(self.pet.pos()) + point,
            Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
        )
        self.pet.mouseReleaseEvent(event)
        self.assertIsNotNone(self.pet._fetch_game)
        self.assertIsNone(self.pet._ball_invitation)

    def test_ignored_ball_invitation_retracts_and_respects_cooldown(self):
        self.pet.machine.request_idle_action(IdleAction.SIT)
        self.pet.machine.inactivity = self.pet.INVITE_AFTER_SECONDS
        self.pet._cursor_near = False
        self.pet._update_ball_invitation(quiet_pose=True)

        self.pet.animator.advance(self.pet.INVITE_ROLL_SECONDS + self.pet.INVITE_WAIT_SECONDS + 0.1)
        self.pet._update_ball_invitation(quiet_pose=True)
        _, radius, ready = self.pet._playable_ball()
        self.assertFalse(ready)
        self.assertLess(radius, 10)

        self.pet.animator.advance(self.pet.INVITE_ROLL_SECONDS)
        self.pet._update_ball_invitation(quiet_pose=True)
        self.assertIsNone(self.pet._playable_ball())
        self.pet._update_ball_invitation(quiet_pose=True)
        self.assertIsNone(self.pet._ball_invitation)

    def test_fetch_button_runs_out_carries_ball_and_returns(self):
        dialog = self.pet._create_command_dialog()
        button = next(button for button in dialog.findChildren(QPushButton) if button.text() == "捡球")
        origin = self.pet._exact_x, self.pet._exact_y
        dialog.show()
        button.click()
        game = self.pet._fetch_game
        self.assertIsNotNone(game)
        self.pet._update_movement(0.04)
        self.assertTrue(self.pet._fetch_ball.isVisible())
        self.assertEqual(self.pet._exact_x, origin[0])

        for _ in range(100):
            self.pet._update_movement(0.04)
            if game.carrying:
                break
        self.assertTrue(game.carrying)
        self.assertAlmostEqual(self.pet._exact_x, game.target_x)
        self.assertFalse(self.pet._fetch_ball.isVisible())

        for _ in range(100):
            self.pet._update_movement(0.04)
            if self.pet._fetch_game is None:
                break
        self.assertIsNone(self.pet._fetch_game)
        self.assertEqual((self.pet._exact_x, self.pet._exact_y), origin)
        self.assertEqual(self.pet.machine.idle_action, IdleAction.SIT)
        self.assertIsNotNone(self.pet._returned_ball_direction)
        self.assertTrue(dialog.isVisible())

        mouth = self.pet._returned_ball_center()
        self.pet.animator.advance(self.pet.FETCH_DROP_SECONDS)
        floor = self.pet._returned_ball_center()
        self.assertGreater(floor.y(), mouth.y())

        self.pet.animator.advance(self.pet.FETCH_BOUNCE_SECONDS / 2)
        self.assertLess(self.pet._returned_ball_center().y(), floor.y())
        self.assertFalse(self.pet._returned_ball_settled())

        self.pet.animator.advance(self.pet.FETCH_BOUNCE_SECONDS)
        self.pet.set_pet_size(320)
        point = self.pet._returned_ball_center() * (self.pet.width() / WINDOW_SIZE)
        move = QMouseEvent(
            QEvent.Type.MouseMove, point, QPointF(self.pet.pos()) + point,
            Qt.MouseButton.NoButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
        )
        self.pet.mouseMoveEvent(move)
        self.assertTrue(self.pet._ball_hovered)
        self.assertEqual(self.pet.cursor().shape(), Qt.CursorShape.PointingHandCursor)
        event = QMouseEvent(
            QEvent.Type.MouseButtonRelease, point, QPointF(self.pet.pos()) + point,
            Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
        )
        self.pet.mouseReleaseEvent(event)
        self.assertIsNotNone(self.pet._fetch_game)
        self.assertFalse(self.pet._ball_hovered)
        self.pet.execute_command("停下")
        self.assertIsNone(self.pet._fetch_game)
        self.assertFalse(self.pet._fetch_ball.isVisible())
        dialog.close()

    def test_level_two_unlocks_handshake_and_plays_a_timed_pose(self):
        yesterday = date.today() - timedelta(days=1)
        store = self.pet.growth_store
        with patch("pet_growth.date") as clock:
            clock.today.return_value = yesterday
            clock.fromisoformat.side_effect = date.fromisoformat
            for _ in range(10):
                store.record("pat")
            for _ in range(3):
                store.record("feed")
        for _ in range(8):
            self.pet.pat()
        self.pet.stats.satiety = 90
        self.pet.feed()
        self.assertIn("解锁握手", self.pet._bubble_text)
        self.pet.growth_store = GrowthStore(store.path)

        dialog = self.pet._create_command_dialog()
        dialog.show()
        button = next(button for button in dialog.findChildren(QPushButton) if button.text() == "握手")
        self.assertTrue(button.isEnabled())
        button.click()
        self.assertEqual(self.pet.machine.idle_action, IdleAction.HANDSHAKE)
        self.assertTrue(dialog.isVisible())

        self.pet.animator.idle_action = IdleAction.HANDSHAKE
        self.pet.animator.advance(self.pet.animator.TRANSITION_SECONDS)
        resting_frame = self.pet.grab().toImage()
        self.pet.animator.idle_elapsed = 0.6
        raised_frame = self.pet.grab().toImage()
        self.assertNotEqual(bytes(resting_frame.constBits()), bytes(raised_frame.constBits()))

        for _ in range(round(HANDSHAKE_SECONDS / 0.1) + 1):
            self.pet.machine.update(0.1, self.pet.stats)
        self.assertEqual(self.pet.machine.idle_action, IdleAction.SIT)
        dialog.deleteLater()

    def test_dialog_relocates_when_pet_is_at_screen_top(self):
        area = self.pet.current_screen_area()
        self.pet._set_position(area.center().x(), area.top())
        dialog = self.pet._create_command_dialog()
        dialog.show()
        self.app.processEvents()
        self.assertGreaterEqual(dialog.y(), area.top())
        self.assertLessEqual(dialog.y() + dialog.height(), area.bottom() + 1)
        self.assertFalse(dialog.geometry().intersects(self.pet.geometry()))
        dialog.close()

    def test_status_dialog(self):
        self.pet.stats.affection = 0
        self.pet.stats.satiety = 6.283
        self.pet.stats.energy = 100
        self.pet.stats.mood = 64.442
        dialog = StatusDialog(self.pet)
        expected = {"affection": 0, "satiety": 6, "energy": 100, "mood": 64}
        self.assertEqual(set(dialog.bars), set(StatusDialog.LABELS))
        self.assertEqual(set(dialog.value_labels), set(StatusDialog.LABELS))
        dialog.show()
        self.app.processEvents()
        for name, value in expected.items():
            bar = dialog.bars[name]
            label = dialog.value_labels[name]
            self.assertEqual((bar.minimum(), bar.maximum()), (0, 100))
            self.assertFalse(bar.isTextVisible())
            self.assertEqual(bar.layoutDirection(), Qt.LayoutDirection.LeftToRight)
            self.assertEqual(label.layoutDirection(), Qt.LayoutDirection.LeftToRight)
            self.assertEqual(bar.value(), value)
            self.assertEqual(label.text(), f"{value} / 100")
            required = label.fontMetrics().horizontalAdvance("100 / 100")
            self.assertLessEqual(required, label.width())

        self.pet.stats.affection = 45.5
        self.pet.stats.satiety = 99.6
        self.pet.stats.energy = 1.4
        self.pet.stats.mood = 72.0
        dialog.refresh()
        for name in StatusDialog.LABELS:
            value = round(getattr(self.pet.stats, name))
            self.assertEqual(dialog.bars[name].value(), value)
            self.assertEqual(dialog.value_labels[name].text(), f"{value} / 100")
        self.assertFalse(dialog.grab().isNull())
        dialog.close()


if __name__ == "__main__":
    unittest.main()
