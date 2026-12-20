"""File Search contracts: indexing completion, retrieval and credential hygiene."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from src.ai_integration.assistant import SYSTEM_PROMPT
from src.ai_integration.client import AIClient, AIError
from src.ai_integration.knowledge import index_manifest


def response(payload, status=200, headers=None):
    result = Mock()
    result.ok = status < 400
    result.status_code = status
    result.headers = headers or {}
    result.json.return_value = payload
    return result


class TestFileSearch(unittest.TestCase):
    def setUp(self):
        self.client = AIClient("test-secret")
        self.store = "fileSearchStores/test-store"
        self.doc = self.store + "/documents/test-doc"
        self.article = {"source_url": "https://support.optisigns.com/hc/en-us/articles/1",
                        "filename": "article-1-test.md"}

    @patch("requests.request")
    def test_create_store_is_an_actual_api_request(self, request):
        request.return_value = response({"name": self.store})
        self.assertEqual(self.client.create_vector_store(), self.store)
        self.assertEqual(request.call_args.args[0], "POST")
        self.assertEqual(request.call_args.kwargs["headers"]["x-goog-api-key"], "test-secret")
        self.assertNotIn("test-secret", request.call_args.args[1])

    @patch("requests.request")
    def test_upload_import_and_active_confirmation(self, request):
        request.side_effect = [
            response({}, headers={"X-Goog-Upload-URL":
                                  "https://generativelanguage.googleapis.com/upload/session"}),
            response({"file": {"name": "files/test-file"}}),
            response({"done": True, "response": {"documentName": self.doc}}),
            response({"state": "STATE_ACTIVE"}),
        ]
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "test.md"
            path.write_text("Content")
            self.assertEqual(self.client.index_file(path, self.store), self.doc)
        payload = request.call_args_list[2].kwargs["json"]
        self.assertEqual(payload["chunkingConfig"]["whiteSpaceConfig"]["maxTokensPerChunk"], 200)

    @patch("requests.request")
    def test_indexing_failure_is_not_success(self, request):
        request.return_value = response({"done": True, "error": {"code": 400}})
        with self.assertRaises(AIError):
            self.client.attach_to_vector_store(self.store, "files/test-file")

    @patch("requests.request")
    def test_bare_document_id_from_live_api_is_resolved(self, request):
        request.side_effect = [
            response({"done": True, "response": {"documentName": "test-doc"}}),
            response({"state": "STATE_ACTIVE"}),
        ]
        self.assertEqual(
            self.client.attach_to_vector_store(self.store, "files/test-file"), self.doc
        )

    @patch("requests.request")
    def test_http_error_redacts_key(self, request):
        request.return_value = response({"error": {"message": "invalid test-secret"}}, 403)
        with self.assertRaises(AIError) as error:
            self.client.get_store(self.store)
        self.assertNotIn("test-secret", str(error.exception))
        self.assertEqual(error.exception.status_code, 403)

    @patch("requests.request")
    def test_metadata_recovery_follows_all_document_pages(self, request):
        request.side_effect = [
            response({"documents": [], "nextPageToken": "second"}),
            response({"documents": [{"name": self.doc, "state": "STATE_ACTIVE",
                                     "customMetadata": [
                                         {"key": "article_id", "stringValue": "1"},
                                         {"key": "content_hash", "stringValue": "abc"},
                                     ]}]}),
        ]
        self.assertEqual(self.client.find_document(self.store, "1", "abc"), self.doc)
        self.assertEqual(request.call_args.kwargs["params"]["pageToken"], "second")
        self.assertEqual(request.call_args.kwargs["params"]["pageSize"], 20)

    @patch("requests.request")
    def test_missing_document_cleanup_is_idempotent(self, request):
        request.return_value = response({"error": {"message": "missing"}}, 404)
        self.client.delete_file(self.doc)

    @patch("requests.request")
    def test_retrieval_prompt_and_citations(self, request):
        request.return_value = response({"candidates": [{
            "content": {"parts": [{"text": "- Add the YouTube URL. [Guide](https://invented.example/doc)"}]},
            "groundingMetadata": {"groundingChunks": [
                {"retrievedContext": {"title": self.article["filename"]}},
            ]},
        }]})
        result = self.client.answer("How?", self.store, {"1": self.article})
        payload = request.call_args.kwargs["json"]
        self.assertEqual(payload["systemInstruction"]["parts"][0]["text"], SYSTEM_PROMPT)
        self.assertEqual(payload["tools"][0]["fileSearch"]["fileSearchStoreNames"], [self.store])
        self.assertNotIn("file_data", json.dumps(payload))
        self.assertIn("Article URL: " + self.article["source_url"], result["text"])
        self.assertNotIn("invented.example", result["text"])

    @patch("requests.request")
    def test_unknown_retrieved_title_is_not_mapped_to_all_articles(self, request):
        request.return_value = response({"candidates": [{
            "content": {"parts": [{"text": "Unsupported"}]},
            "groundingMetadata": {"groundingChunks": [{"retrievedContext": {}}]},
        }]})
        result = self.client.answer("Unknown?", self.store, {"1": self.article})
        self.assertEqual(result["citations"], [])

    @patch("requests.request")
    def test_ungrounded_response_is_not_presented_as_factual(self, request):
        request.return_value = response({"candidates": [{
            "content": {"parts": [{"text": "An unsupported answer"}]},
        }]})
        result = self.client.answer("Unknown?", self.store, {"1": self.article})
        self.assertEqual(result["citations"], [])
        self.assertNotIn("unsupported answer", result["text"])

    def test_failed_index_does_not_checkpoint_document(self):
        client = Mock(spec=AIClient)
        client.create_vector_store.return_value = self.store
        client.find_document.return_value = None
        client.upload_file.side_effect = AIError("quota")
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "markdown").mkdir()
            (root / "markdown/test.md").write_text("Text")
            manifest = root / "manifest.json"
            manifest.write_text(json.dumps({"status": "success", "articles": [
                {"id": str(i), "filename": "test.md", "title": "T", "source_url": "url"}
                for i in range(30)
            ]}))
            state = root / "state.json"
            with patch.dict("os.environ", {"FILE_SEARCH_STORE_NAME": ""}):
                with self.assertRaises(AIError):
                    index_manifest(client, manifest, state, limit=1)
            self.assertEqual(json.loads(state.read_text())["articles"], {})
