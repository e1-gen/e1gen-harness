"""Tests for session handoff state management."""

import tempfile
import unittest
from pathlib import Path
from agent_harness.memory.handoff import HandoffState


class TestHandoffState(unittest.TestCase):
    def test_roundtrip_markdown(self):
        state = HandoffState(
            task_id="TASK-101",
            goal="Refactor authentication layer",
            status="in_progress",
            decisions=["Use JWT with Ed25519 signatures", "Keep token cache in memory"],
            next_steps=["Write unit tests", "Run UB-Mode quality gate"],
        )
        md = state.to_markdown()
        parsed = HandoffState.from_markdown(md)

        self.assertEqual(parsed.task_id, "TASK-101")
        self.assertEqual(parsed.status, "in_progress")
        self.assertEqual(parsed.goal, "Refactor authentication layer")
        self.assertEqual(len(parsed.decisions), 2)
        self.assertEqual(len(parsed.next_steps), 2)

    def test_file_persistence(self):
        with tempfile.TemporaryDirectory() as tmp:
            file_path = Path(tmp) / "HANDOFF.md"
            state = HandoffState(
                task_id="TASK-202",
                goal="Prepare evaluation benchmark",
                status="ready_for_review",
                decisions=["Store metrics in JSONL"],
                next_steps=["Generate summary report"],
            )
            state.write_to(file_path)
            loaded = HandoffState.read_from(file_path)
            self.assertEqual(loaded.task_id, "TASK-202")
            self.assertEqual(loaded.status, "ready_for_review")


if __name__ == "__main__":
    unittest.main()
