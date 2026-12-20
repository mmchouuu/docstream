"""Checkpoint corruption, durable atomic replacement and single-writer checks."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src.synchronization.state_manager import StateError, StateManager


class TestStateManager(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.manager = StateManager(str(self.root / "state.json"))

    def tearDown(self):
        self.temp.cleanup()

    def test_missing_state_and_roundtrip(self):
        self.assertEqual(self.manager.load_state(), {"articles": {}})
        state = {"schema_version": 2, "articles": {"1": {"title": "Guide"}}}
        self.manager.save_state(state)
        self.assertEqual(self.manager.load_state(), state)

    def test_corrupt_or_unsupported_state_is_not_reset(self):
        path = self.manager.state_file_path
        for content in ("invalid JSON", '{"articles":[]}', '{"articles":{},"schema_version":99}'):
            with self.subTest(content=content):
                path.write_text(content)
                with self.assertRaises(StateError):
                    self.manager.load_state()
                self.assertEqual(path.read_text(), content)

    def test_failed_atomic_replace_preserves_previous_state(self):
        original = {"articles": {"1": {"title": "Original"}}}
        self.manager.save_state(original)
        with patch("src.synchronization.state_manager.os.replace", side_effect=OSError("Disk full")):
            with self.assertRaises(OSError):
                self.manager.save_state({"articles": {}})
        self.assertEqual(self.manager.load_state(), original)
        self.assertEqual(list(self.root.glob("*.tmp")), [])

    def test_lock_excludes_a_second_writer_and_is_released(self):
        other = StateManager(str(self.manager.state_file_path))
        with self.manager.locked():
            with self.assertRaises(StateError):
                with other.locked():
                    self.fail("A second writer acquired the checkpoint")
        with other.locked():
            self.assertEqual(other.load_state(), {"articles": {}})
