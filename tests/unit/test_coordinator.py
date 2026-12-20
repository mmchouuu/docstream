"""Behavioral delta/recovery tests using a stateful in-memory Gemini service."""

import copy
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src.ai_integration.client import AIClient, AIError
from src.ingestion.normalizer import HtmlNormalizer
from src.synchronization.coordinator import SyncCoordinator
from src.synchronization.state_manager import StateError, StateManager


class FakeGemini(AIClient):
    def __init__(self):
        self.store = "fileSearchStores/test-store"
        self.documents = {}
        self.uploads = []
        self.files = {}
        self.imports = 0
        self.deletes = []
        self.fail_upload = False
        self.fail_delete = False
        self.ambiguous_import = False
        self.fail_read = False
        self.before_delete = None

    def create_vector_store(self, name="DocStream"):
        return self.store

    def get_store(self, name):
        return {"name": name}

    def get_document(self, name):
        if self.fail_read:
            raise AIError("Network timeout")
        if name not in self.documents:
            raise AIError("Missing document", 404)
        return copy.deepcopy(self.documents[name])

    def list_documents(self, store):
        return copy.deepcopy(list(self.documents.values()))

    def upload_file(self, path):
        self.uploads.append(path.read_text(encoding="utf-8"))
        if self.fail_upload:
            self.fail_upload = False
            raise AIError("Upload failed")
        name = "files/f" + str(len(self.uploads))
        self.files[name] = path.name
        return name

    def start_import(self, store, file_id, metadata=None):
        self.imports += 1
        name = store + "/documents/d" + str(self.imports)
        self.documents[name] = {
            "name": name, "state": "STATE_ACTIVE", "displayName": self.files[file_id],
            "customMetadata": [{"key": k, "stringValue": v} for k, v in metadata.items()],
        }
        if self.ambiguous_import:
            self.ambiguous_import = False
            raise AIError("Response lost after import")
        return {"done": True, "response": {"documentName": name}}

    def finish_import(self, store, operation):
        name = operation["response"]["documentName"]
        self.wait_document(name)
        return name

    def wait_document(self, name):
        doc = self.get_document(name)
        if doc["state"] != "STATE_ACTIVE":
            raise AIError("Not ACTIVE")
        return doc

    def find_document(self, store, article_id, checksum):
        for doc in self.documents.values():
            meta = {m["key"]: m["stringValue"] for m in doc["customMetadata"]}
            if meta == {"article_id": article_id, "content_hash": checksum}:
                return doc["name"]
        return None

    def delete_file(self, name):
        if self.before_delete:
            self.before_delete(name)
        if self.fail_delete:
            self.fail_delete = False
            raise AIError("Cleanup failed", 503)
        self.deletes.append(name)
        self.documents.pop(name, None)


def article(value=1, body="Hello", title="Guide", **extra):
    return {"id": value, "title": title, "body": "<p>" + body + "</p>",
            "html_url": f"https://support.optisigns.com/hc/en-us/articles/{value}", **extra}


class TestSyncCoordinator(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.manager = StateManager(str(self.root / "state.json"))
        self.normalizer = HtmlNormalizer()
        self.client = FakeGemini()
        self.coordinator = SyncCoordinator(
            self.manager, self.normalizer, str(self.root / "markdown"), self.client
        )

    def tearDown(self):
        self.temp.cleanup()

    def test_first_run_and_unchanged_second_run(self):
        success, first = self.coordinator.sync([article()])
        self.assertTrue(success)
        self.assertEqual(first["added"], 1)
        success, second = self.coordinator.sync([article()])
        self.assertTrue(success)
        self.assertEqual(second, {"added": 0, "updated": 0, "skipped": 1, "failed": 0})
        self.assertEqual(len(self.client.uploads), 1)
        self.assertEqual(self.client.deletes, [])

    def test_one_changed_article_only_replaces_that_article(self):
        self.coordinator.sync([article(1), article(2)])
        old = self.manager.load_state()["articles"]["1"]["document_name"]

        def assert_published_before_delete(name):
            state = self.manager.load_state()
            new = state["articles"]["1"]["document_name"]
            self.assertNotEqual(new, old)
            self.assertEqual(self.client.documents[new]["state"], "STATE_ACTIVE")
        self.client.before_delete = assert_published_before_delete
        success, stats = self.coordinator.sync([article(1, body="Changed"), article(2)])
        self.assertTrue(success)
        self.assertEqual((stats["updated"], stats["skipped"]), (1, 1))
        self.assertEqual(len(self.client.uploads), 3)
        self.assertEqual(self.client.deletes, [old])

    def test_timestamp_only_does_not_upload_but_title_and_url_do(self):
        self.coordinator.sync([article(updated_at="2026-01-01")])
        self.coordinator.sync([article(updated_at="2026-02-01")])
        self.assertEqual(len(self.client.uploads), 1)
        self.coordinator.sync([article(title="Renamed")])
        changed = article(title="Renamed")
        changed["html_url"] += "-new-url"
        self.coordinator.sync([changed])
        self.assertEqual(len(self.client.uploads), 3)

    def test_absence_from_partial_snapshot_never_deletes(self):
        self.coordinator.sync([article(1), article(2)])
        self.coordinator.sync([article(1)])
        self.assertEqual(set(self.manager.load_state()["articles"]), {"1", "2"})
        self.assertEqual(self.client.deletes, [])

    def test_local_only_history_is_uploaded_when_remote_is_enabled(self):
        local = SyncCoordinator(self.manager, self.normalizer, str(self.root / "markdown"))
        local.sync([article()])
        success, stats = self.coordinator.sync([article()])
        self.assertTrue(success)
        self.assertEqual(stats["skipped"], 0)
        self.assertEqual(len(self.client.uploads), 1)

    def test_missing_remote_document_is_reuploaded(self):
        self.coordinator.sync([article()])
        self.client.documents.clear()
        success, stats = self.coordinator.sync([article()])
        self.assertTrue(success)
        self.assertEqual(stats["updated"], 1)
        self.assertEqual(len(self.client.uploads), 2)

    def test_network_error_is_not_treated_as_remote_missing(self):
        self.coordinator.sync([article()])
        self.client.fail_read = True
        success, stats = self.coordinator.sync([article()])
        self.assertFalse(success)
        self.assertEqual(stats["failed"], 1)
        self.assertEqual(len(self.client.uploads), 1)

    def test_upload_failure_keeps_old_document_and_other_articles_continue(self):
        self.coordinator.sync([article()])
        old = self.manager.load_state()["articles"]["1"]["document_name"]
        self.client.fail_upload = True
        success, stats = self.coordinator.sync([article(body="Changed"), article(2)])
        self.assertFalse(success)
        self.assertEqual(stats["failed"], 1)
        self.assertIn("2", self.manager.load_state()["articles"])
        self.assertIn(old, self.client.documents)
        self.assertEqual(self.client.deletes, [])
        success, stats = self.coordinator.sync([article(body="Changed"), article(2)])
        self.assertTrue(success)
        self.assertEqual(stats["updated"], 1)
        self.assertEqual(stats["skipped"], 1)

    def test_cleanup_failure_retries_without_another_upload(self):
        self.coordinator.sync([article()])
        self.client.fail_delete = True
        success, _ = self.coordinator.sync([article(body="Changed")])
        self.assertFalse(success)
        self.assertEqual(len(self.client.documents), 2)
        success, stats = self.coordinator.sync([article(body="Changed")])
        self.assertTrue(success)
        self.assertEqual(stats["updated"], 1)
        self.assertEqual(len(self.client.uploads), 2)
        self.assertEqual(len(self.client.documents), 1)
        self.assertEqual(self.manager.load_state()["last_run"]["files_indexed"], 0)

    def test_lost_import_response_recovers_by_metadata_without_duplicate(self):
        self.client.ambiguous_import = True
        success, _ = self.coordinator.sync([article()])
        self.assertFalse(success)
        success, _ = self.coordinator.sync([article()])
        self.assertTrue(success)
        self.assertEqual(self.client.imports, 1)
        self.assertEqual(len(self.client.uploads), 1)

    def test_checkpoint_failure_after_index_keeps_old_until_recovery(self):
        self.coordinator.sync([article()])
        old = self.manager.load_state()["articles"]["1"]["document_name"]
        save = self.manager.save_state

        def fail_on_indexed(state):
            if any(p["phase"] == "indexed" for p in state["pending_operations"].values()):
                raise OSError("Disk full")
            save(state)

        with patch.object(self.manager, "save_state", side_effect=fail_on_indexed):
            with self.assertRaises(OSError):
                self.coordinator.sync([article(body="Changed")])
        self.assertIn(old, self.client.documents)
        self.assertEqual(self.client.deletes, [])
        success, _ = self.coordinator.sync([article(body="Changed")])
        self.assertTrue(success)
        self.assertEqual(len(self.client.uploads), 2)
        self.assertEqual(self.client.deletes, [old])

    def test_initial_save_failure_prevents_upload(self):
        with patch.object(self.manager, "save_state", side_effect=OSError("Disk full")):
            with self.assertRaises(OSError):
                self.coordinator.sync([article()])
        self.assertEqual(self.client.uploads, [])

    def test_p3_checkpoint_migrates_with_backup_and_no_reindex(self):
        first = article()
        markdown = self.normalizer.normalize(first)
        name = self.client.store + "/documents/p3-existing"
        self.client.documents[name] = {"state": "STATE_ACTIVE", "displayName": "Existing"}
        old_state = {"store_name": self.client.store, "articles": {"1": {
            "title": first["title"], "source_url": first["html_url"],
            "filename": self.normalizer.article_filename(first),
            "document_name": name, "checksum": self.coordinator.calculate_checksum(markdown),
        }}}
        self.manager.save_state(old_state)
        success, stats = self.coordinator.sync([first])
        self.assertTrue(success)
        self.assertEqual(stats["skipped"], 1)
        self.assertEqual(self.client.uploads, [])
        self.assertTrue((self.root / "state.v1.bak").exists())
        self.assertEqual(self.manager.load_state()["schema_version"], 2)

    def test_store_mismatch_does_not_reset_or_upload(self):
        self.coordinator.sync([article()])
        self.coordinator.vector_store_id = "fileSearchStores/another"
        with self.assertRaises(StateError):
            self.coordinator.sync([article()])
        self.assertEqual(len(self.client.uploads), 1)

    def test_lost_mapping_is_recovered_from_remote_metadata(self):
        self.coordinator.sync([article()])
        state = self.manager.load_state()
        del state["articles"]["1"]["document_name"]
        self.manager.save_state(state)
        success, stats = self.coordinator.sync([article()])
        self.assertTrue(success)
        self.assertEqual(stats["skipped"], 1)
        self.assertEqual(len(self.client.uploads), 1)

    def test_missing_hash_cannot_be_adopted_as_an_unchanged_p3_payload(self):
        self.coordinator.sync([article()])
        state = self.manager.load_state()
        state["articles"]["1"].pop("hash_version")
        state["articles"]["1"]["checksum"] = None
        for document in self.client.documents.values():
            document["customMetadata"] = []
        self.manager.save_state(state)
        success, stats = self.coordinator.sync([article()])
        self.assertTrue(success)
        self.assertEqual(stats["updated"], 1)
        self.assertEqual(len(self.client.uploads), 2)

    def test_missing_new_document_does_not_cause_old_document_deletion(self):
        self.coordinator.sync([article()])
        old = self.manager.load_state()["articles"]["1"]["document_name"]
        self.client.fail_delete = True
        self.coordinator.sync([article(body="Changed")])
        new = self.manager.load_state()["articles"]["1"]["document_name"]
        self.client.documents.pop(new)
        success, _ = self.coordinator.sync([article(body="Changed")])
        self.assertFalse(success)
        self.assertIn(old, self.client.documents)
        success, _ = self.coordinator.sync([article(body="Changed")])
        self.assertTrue(success)
        self.assertEqual(len(self.client.documents), 1)

    def test_unknown_legacy_store_requires_checkpoint_instead_of_duplicate_upload(self):
        self.client.documents[self.client.store + "/documents/legacy"] = {
            "name": "legacy", "state": "STATE_ACTIVE",
        }
        self.coordinator.vector_store_id = self.client.store
        with self.assertRaises(StateError):
            self.coordinator.sync([article()])
        self.assertEqual(self.client.uploads, [])

    def test_invalid_article_does_not_prevent_remaining_valid_article(self):
        invalid = article()
        invalid["body"] = 123
        success, stats = self.coordinator.sync([invalid, article(2)])
        self.assertFalse(success)
        self.assertEqual((stats["failed"], stats["added"]), (1, 1))

    def test_polling_http_error_keeps_operation_for_resume_not_reimport(self):
        finish = self.client.finish_import
        with patch.object(self.client, "finish_import", side_effect=AIError("Polling failed", 503)):
            success, _ = self.coordinator.sync([article()])
        self.assertFalse(success)
        self.assertEqual(self.manager.load_state()["pending_operations"]["1"]["phase"], "importing")
        success, _ = self.coordinator.sync([article()])
        self.assertTrue(success)
        self.assertEqual(self.client.imports, 1)
        self.assertEqual(len(self.client.uploads), 1)

    def test_lost_checkpoint_with_backup_fails_instead_of_creating_new_store(self):
        self.coordinator.sync([article()])
        self.manager.state_file_path.with_suffix(".v1.bak").write_text('{"articles":{}}')
        self.manager.state_file_path.unlink()
        with self.assertRaises(StateError):
            self.coordinator.sync([article()])
        self.assertEqual(len(self.client.uploads), 1)

    def test_document_disappearing_after_index_checkpoint_can_be_retried(self):
        self.coordinator.sync([article()])
        save = self.manager.save_state

        def stop_after_index(state):
            if any(p["phase"] == "indexed" for p in state["pending_operations"].values()):
                save(state)
                raise OSError("Process stopped after indexing")
            save(state)

        with patch.object(self.manager, "save_state", side_effect=stop_after_index):
            with self.assertRaises(OSError):
                self.coordinator.sync([article(body="Changed")])
        pending = self.manager.load_state()["pending_operations"]["1"]
        self.client.documents.pop(pending["new_document"])
        success, _ = self.coordinator.sync([article(body="Changed")])
        self.assertFalse(success)
        self.assertEqual(self.manager.load_state()["pending_operations"]["1"]["phase"], "prepared")
        success, _ = self.coordinator.sync([article(body="Changed")])
        self.assertTrue(success)

    def test_restored_stale_checkpoint_adopts_existing_new_version_and_cleans_old(self):
        self.coordinator.sync([article()])
        stale = self.manager.load_state()
        self.client.fail_delete = True
        self.coordinator.sync([article(body="Changed")])
        self.assertEqual(len(self.client.documents), 2)
        self.manager.save_state(stale)
        success, stats = self.coordinator.sync([article(body="Changed")])
        self.assertTrue(success)
        self.assertEqual(stats["updated"], 1)
        self.assertEqual(len(self.client.uploads), 2)
        self.assertEqual(len(self.client.documents), 1)
