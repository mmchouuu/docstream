"""Cloud bootstrap must preserve checkpoints and never silently reset them."""

import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from scripts.checkpoint import main, prepare
from src.synchronization.state_manager import StateManager


class TestCloudCheckpoint(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.manager = StateManager(str(self.root / "state/file_search.json"))
        self.state = {
            "schema_version": 2, "provider": "gemini", "store_name": "fileSearchStores/test",
            "articles": {str(i): {"document_name": f"fileSearchStores/test/documents/d{i}"}
                         for i in range(30)}, "pending_operations": {},
        }

    def tearDown(self):
        self.temp.cleanup()

    def test_seed_once_then_restore_current_state_instead_of_old_seed(self):
        with patch.dict(os.environ, {"BOOTSTRAP_STATE_JSON": json.dumps(self.state)}):
            prepare(self.root)
            current = self.manager.load_state()
            current["last_run"] = {"added": 1, "status": "failure"}
            current["pending_operations"]["1"] = {
                "phase": "importing", "entry": {"filename": "article-1-guide.md"},
            }
            self.manager.save_state(current)
            self.assertEqual(prepare(self.root, restored=True), current)

    def test_missing_restored_checkpoint_cannot_fall_back_to_seed(self):
        with patch.dict(os.environ, {"BOOTSTRAP_STATE_JSON": json.dumps(self.state)}):
            with self.assertRaisesRegex(ValueError, "refusing bootstrap"):
                prepare(self.root, restored=True)
        self.assertFalse(self.manager.state_file_path.exists())

    def test_invalid_seed_or_corrupt_existing_state_is_not_published(self):
        invalid = {**self.state, "articles": {}}
        with patch.dict(os.environ, {"BOOTSTRAP_STATE_JSON": json.dumps(invalid)}):
            with self.assertRaises(ValueError):
                prepare(self.root)
        self.assertFalse(self.manager.state_file_path.exists())
        self.manager.state_file_path.parent.mkdir(parents=True)
        self.manager.state_file_path.write_text("corrupt")
        with patch.dict(os.environ, {"BOOTSTRAP_STATE_JSON": json.dumps(self.state)}):
            with self.assertRaises(ValueError):
                prepare(self.root)
        self.assertEqual(self.manager.state_file_path.read_text(), "corrupt")

    def test_failed_job_summary_does_not_present_old_success_counters(self):
        self.manager.save_state({**self.state, "last_run": {"added": 30, "status": "success"}})
        summary = self.root / "summary.md"
        with patch("sys.argv", ["checkpoint", "summary", "--data-dir", str(self.root)]), \
             patch.dict(os.environ, {"SYNC_OUTCOME": "failure", "JOB_STATUS": "failure",
                                     "GITHUB_STEP_SUMMARY": str(summary)}), redirect_stdout(io.StringIO()):
            main()
        text = summary.read_text()
        self.assertIn("did not complete", text)
        self.assertNotIn("added: 30", text)
