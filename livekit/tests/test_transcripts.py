import json
import tempfile
import unittest
from pathlib import Path

from host.transcripts import transcript_markdown, write_session_report


def sample_report() -> dict:
    return {
        "job_id": "job-1",
        "room": "madam-test",
        "started_at": 1_700_000_000.0,
        "timestamp": 1_700_000_010.0,
        "close_reason": "CR_USER_INITIATED",
        "user_turns": 2,
        "chat_history": {
            "items": [
                {
                    "type": "message",
                    "role": "user",
                    "content": ["Hallo Madam"],
                    "interrupted": False,
                },
                {
                    "type": "message",
                    "role": "assistant",
                    "content": ["Hallo, waarmee kan ik helpen?"],
                    "interrupted": False,
                },
                {
                    "type": "function_call",
                    "name": "fetch",
                },
            ]
        },
    }


class TranscriptStoreTests(unittest.TestCase):
    def test_markdown_keeps_spoken_messages_only(self) -> None:
        markdown = transcript_markdown(sample_report())
        self.assertIn("**Gebruiker:** Hallo Madam", markdown)
        self.assertIn("**Madam:** Hallo, waarmee kan ik helpen?", markdown)
        self.assertNotIn("function_call", markdown)

    def test_writes_unique_json_markdown_and_index(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            session_id, json_path, markdown_path = write_session_report(
                sample_report(), root
            )
            self.assertTrue(json_path.is_file())
            self.assertTrue(markdown_path.is_file())
            data = json.loads(json_path.read_text(encoding="utf-8"))
            self.assertEqual(data["session_id"], session_id)
            self.assertEqual(data["room"], "madam-test")
            self.assertEqual(data["started_at"], 1_700_000_000.0)
            index = (root / "index.jsonl").read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(index), 1)
            self.assertEqual(json.loads(index[0])["session_id"], session_id)

    def test_missing_started_at_falls_back_to_timestamp(self) -> None:
        report = sample_report()
        report.pop("started_at")
        with tempfile.TemporaryDirectory() as tmp:
            _session_id, json_path, _markdown_path = write_session_report(
                report, Path(tmp)
            )
            data = json.loads(json_path.read_text(encoding="utf-8"))
            self.assertEqual(data["started_at"], report["timestamp"])

    def test_two_sessions_do_not_overwrite(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            first = write_session_report(sample_report(), root, session_id="a")
            second = write_session_report(sample_report(), root, session_id="b")
            self.assertNotEqual(first[1], second[1])
            self.assertEqual(len(list(root.glob("*.json"))), 2)


if __name__ == "__main__":
    unittest.main()
