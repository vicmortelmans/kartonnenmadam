import unittest

from host.agent import ControlState


class ControlStateTests(unittest.TestCase):
    def test_short_starts_listening(self) -> None:
        state = ControlState()
        result = state.on_button("short")
        self.assertEqual(result["action"], "session_started")
        self.assertEqual(state.value, "listening")
        self.assertEqual(state.led, "on")

    def test_repeated_short_is_idempotent(self) -> None:
        state = ControlState()
        state.on_button("short")
        result = state.on_button("short")
        self.assertEqual(result["action"], "already_listening")
        self.assertEqual(state.value, "listening")

    def test_long_ends_active_session(self) -> None:
        state = ControlState()
        state.on_button("short")
        result = state.on_button("long")
        self.assertEqual(result["action"], "session_ended")
        self.assertEqual(state.value, "idle")
        self.assertEqual(state.led, "off")

    def test_long_while_idle_is_ignored(self) -> None:
        state = ControlState()
        result = state.on_button("long")
        self.assertEqual(result["action"], "ignored_idle")
        self.assertEqual(state.value, "idle")

    def test_short_interrupts_speaking(self) -> None:
        state = ControlState()
        state.value = "speaking"
        result = state.on_button("short")
        self.assertEqual(result["action"], "interrupted")
        self.assertEqual(state.value, "listening")
        self.assertEqual(state.led, "on")

    def test_short_while_thinking_is_busy(self) -> None:
        state = ControlState()
        state.value = "thinking"
        result = state.on_button("short")
        self.assertEqual(result["action"], "busy_thinking")
        self.assertEqual(state.value, "thinking")


if __name__ == "__main__":
    unittest.main()
