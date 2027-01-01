import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import main as app


class NotificationLogicTests(unittest.TestCase):
    def setUp(self):
        app.last_ob_notification = None
        app.last_lb_notification = None
        app.fsd_active = False
        app.previous_ups_status = None
        self.messages = []
        self.sender = patch.object(
            app, "send_to_recipients", side_effect=self.messages.append
        )
        self.sender.start()
        self.addCleanup(self.sender.stop)

    def test_initial_ol_does_not_send_power_restored_message(self):
        app.process_ups_status({"ups.status": "OL"})
        self.assertEqual(self.messages, [])

    def test_ob_to_ol_sends_power_restored_message(self):
        app.process_ups_status({"ups.status": "OB"})
        app.process_ups_status({"ups.status": "OL"})
        self.assertEqual(len(self.messages), 2)
        self.assertIn("ЭЛЕКТРОПИТАНИЕ ОТКЛЮЧЕНО", self.messages[0])
        self.assertIn("ЭЛЕКТРОПИТАНИЕ ВОССТАНОВЛЕНО", self.messages[1])

    def test_ol_to_ob_sends_power_lost_message(self):
        app.process_ups_status({"ups.status": "OL"})
        app.process_ups_status({"ups.status": "OB"})
        app.process_ups_status({"ups.status": "OB"})
        self.assertEqual(len(self.messages), 1)
        self.assertIn("ЭЛЕКТРОПИТАНИЕ ОТКЛЮЧЕНО", self.messages[0])

    def test_initial_ob_sends_power_lost_message(self):
        app.process_ups_status({"ups.status": "OB"})
        self.assertEqual(len(self.messages), 1)
        self.assertIn("ЭЛЕКТРОПИТАНИЕ ОТКЛЮЧЕНО", self.messages[0])

    def test_ob_reminder_repeats_every_five_minutes(self):
        times = [0, 299, 300, 599, 600]
        with (
            patch.object(app, "POWER_REPEAT_INTERVAL_SECONDS", 300),
            patch.object(app.time, "monotonic", side_effect=times),
        ):
            for _ in times:
                app.process_ups_status({"ups.status": "OB"})

        self.assertEqual(len(self.messages), 3)
        self.assertTrue(
            all("ЭЛЕКТРОПИТАНИЕ ОТКЛЮЧЕНО" in message for message in self.messages)
        )

    def test_ob_reminder_timer_resets_when_power_is_restored(self):
        times = [0, 100, 101]
        with (
            patch.object(app, "POWER_REPEAT_INTERVAL_SECONDS", 300),
            patch.object(app.time, "monotonic", side_effect=times),
        ):
            app.process_ups_status({"ups.status": "OB"})
            app.process_ups_status({"ups.status": "OL"})
            app.process_ups_status({"ups.status": "OB"})

        self.assertEqual(len(self.messages), 3)
        self.assertIn("ЭЛЕКТРОПИТАНИЕ ВОССТАНОВЛЕНО", self.messages[1])
        self.assertIn("ЭЛЕКТРОПИТАНИЕ ОТКЛЮЧЕНО", self.messages[2])

    def test_fsd_sends_separate_emergency_message(self):
        app.process_ups_status({"ups.status": "OL"})
        app.process_ups_status({"ups.status": "FSD OB LB"})
        self.assertEqual(len(self.messages), 1)
        self.assertIn("АВАРИЯ ЭЛЕКТРОПИТАНИЯ", self.messages[0])

    def test_lb_sends_immediately_without_fsd(self):
        app.process_ups_status({"ups.status": "OL"})
        app.process_ups_status({"ups.status": "OB LB"})
        self.assertEqual(len(self.messages), 2)
        self.assertIn("ЭЛЕКТРОПИТАНИЕ ОТКЛЮЧЕНО", self.messages[0])
        self.assertIn("НИЗКИЙ ЗАРЯД", self.messages[1])


if __name__ == "__main__":
    unittest.main()
