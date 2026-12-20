"""Incremental article synchronization with a durable replacement journal."""

import hashlib
import json
import logging
import os
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from src.ai_integration.client import AIClient, AIError
from src.ingestion.normalizer import HtmlNormalizer
from src.synchronization.state_manager import StateError, StateManager

logger = logging.getLogger(__name__)
HASH_VERSION = "markdown-v2-chunk-200-20"


class SyncCoordinator:
    @staticmethod
    def estimate_chunks(markdown: str) -> int:
        """Estimate 200-word windows with 20-word overlap, not provider totals."""
        words = len(markdown.split())
        return 0 if not words else 1 + max(0, (words - 200 + 179) // 180)

    def __init__(
        self, state_manager: StateManager, normalizer: HtmlNormalizer,
        markdown_dir: str, ai_client: Optional[AIClient] = None,
        vector_store_id: Optional[str] = None,
    ) -> None:
        self.state_manager = state_manager
        self.normalizer = normalizer
        self.markdown_dir = Path(markdown_dir)
        self.ai_client = ai_client
        self.vector_store_id = vector_store_id

    @staticmethod
    def calculate_checksum(content: str) -> str:
        return hashlib.sha256(content.encode("utf-8")).hexdigest()

    @classmethod
    def content_checksum(cls, markdown: str, title: str, source_url: str) -> str:
        text = markdown.replace("\r\n", "\n")
        # Source timestamps/front matter are descriptive, not content changes.
        if text.startswith("---\n") and "\n---\n" in text[4:]:
            text = text.split("\n---\n", 1)[1]
        canonical = json.dumps(
            [HASH_VERSION, title, source_url, text.strip()], ensure_ascii=False,
            separators=(",", ":"),
        )
        return cls.calculate_checksum(canonical)

    def _save(self, state: Dict[str, Any]) -> None:
        self.state_manager.save_state(state)

    def _wait_replacement(self, pending: Dict[str, Any], state: Dict[str, Any]) -> Dict[str, Any]:
        try:
            return self.ai_client.wait_document(pending["new_document"])
        except AIError as error:
            if error.operation_failed or error.status_code == 404:
                pending["phase"] = "prepared"
                pending.pop("operation", None)
                self._save(state)
            raise

    def _initialize(self, state: Dict[str, Any]) -> None:
        client = self.ai_client
        provider = "gemini" if client else "local"
        if state.get("provider") not in (None, "local", provider):
            raise StateError("Provider mismatch; use a separate checkpoint.")
        previous_store = state.get("store_name")
        if client and not previous_store and any(item.get("document_name") for item in state["articles"].values()):
            raise StateError("Remote mappings have no store identity.")
        if not client and state.get("pending_operations"):
            raise StateError("Remote recovery requires an AI client.")
        store = self.vector_store_id or previous_store
        if client:
            if previous_store and store != previous_store:
                raise StateError("Store mismatch; use a separate checkpoint.")
            if store:
                client.get_store(store)
                if not state["articles"]:
                    for document in client.list_documents(store):
                        tags = {item["key"]: item.get("stringValue")
                                for item in document.get("customMetadata", [])}
                        if not tags.get("article_id") or not tags.get("content_hash"):
                            raise StateError("Untracked remote documents; restore the checkpoint instead of re-uploading.")
            else:
                store = client.create_vector_store()
            self.vector_store_id = store
        elif previous_store:
            raise StateError("Remote state cannot be opened in local-only mode.")
        state.update(schema_version=2, provider=provider, store_name=store)
        state.setdefault("pending_operations", {})
        self._save(state)

    def _resume(self, article_id: str, state: Dict[str, Any]) -> str:
        """Finish an existing intent before considering another article version."""
        client = self.ai_client
        pending = state["pending_operations"][article_id]
        store = self.vector_store_id
        if pending["phase"] == "prepared":
            with tempfile.TemporaryDirectory(dir=self.markdown_dir) as temp:
                path = Path(temp) / pending["entry"]["filename"]
                path.write_text(pending["markdown"], encoding="utf-8")
                pending["file_id"] = client.upload_file(path)
            pending["phase"] = "uploaded"
            self._save(state)
        if pending["phase"] == "uploaded":
            pending["phase"] = "importing"
            self._save(state)
            try:
                operation = client.start_import(store, pending["file_id"], {
                    "article_id": article_id, "content_hash": pending["entry"]["checksum"],
                })
            except AIError as error:
                if error.status_code in (400, 401, 403, 404, 413, 415, 422, 429):
                    # A definite rejection is safe to retry; a network timeout
                    # is ambiguous and must be reconciled instead of reimported.
                    pending["phase"] = "prepared"
                    self._save(state)
                raise
            pending["operation"] = operation
            self._save(state)
        if pending["phase"] == "importing":
            if "operation" in pending:
                try:
                    document = client.finish_import(store, pending["operation"])
                except AIError as error:
                    if error.operation_failed:
                        pending["phase"] = "prepared"
                        pending.pop("operation", None)
                        self._save(state)
                    raise
            else:
                document = client.find_document(store, article_id, pending["entry"]["checksum"])
                if not document:
                    raise AIError("Import outcome unknown; retry later for reconciliation.")
                client.wait_document(document)
            self.indexed_this_run += 1
            pending["new_document"] = document
            pending["phase"] = "indexed"
            self._save(state)
        if pending["phase"] == "indexed":
            document = pending["new_document"]
            remote = self._wait_replacement(pending, state)
            state["articles"][article_id] = {
                **pending["entry"], "document_name": document,
                "remote_title": remote.get("displayName", pending["entry"]["filename"]),
            }
            pending["phase"] = "cleanup"
            self._save(state)
        old = pending.get("old_document")
        self._wait_replacement(pending, state)
        if old and old != pending["new_document"]:
            if not old.startswith(store + "/documents/"):
                raise StateError("Refusing cleanup outside the selected store.")
            client.delete_file(old)
        action = pending["action"]
        del state["pending_operations"][article_id]
        self._save(state)
        return action

    def sync(self, current_articles: List[Dict[str, Any]]) -> Tuple[bool, Dict[str, int]]:
        self.markdown_dir.mkdir(parents=True, exist_ok=True)
        with self.state_manager.locked():
            if (not self.state_manager.state_file_path.exists()
                    and self.state_manager.state_file_path.with_suffix(".v1.bak").exists()):
                raise StateError("Checkpoint missing; restore its backup before synchronizing.")
            state = self.state_manager.load_state()
            if state.get("schema_version") is None and self.state_manager.state_file_path.exists():
                backup = self.state_manager.state_file_path.with_suffix(".v1.bak")
                if not backup.exists():
                    StateManager(str(backup)).save_state(state)
            self._initialize(state)
            self.indexed_this_run = 0
            self.estimated_chunks_this_run = 0
            self.estimated_chunk_files_this_run = 0
            stats = {"added": 0, "updated": 0, "skipped": 0, "failed": 0}
            failed_ids = set()
            resumed_ids = set()
            # Resume even if an article is missing from this partial snapshot.
            for article_id in list(state["pending_operations"]):
                try:
                    action = self._resume(article_id, state)
                    stats[action] += 1
                    resumed_ids.add(article_id)
                except AIError as error:
                    logger.error("Recovery failed for article %s: %s", article_id, error)
                    failed_ids.add(article_id)
                    stats["failed"] += 1
            seen = set()
            for article in current_articles:
                article_id = str(article.get("id", ""))
                if not article_id.isdigit():
                    raise ValueError("Numeric article IDs are required.")
                if article_id in seen:
                    raise ValueError("Duplicate article ID in synchronization input.")
                seen.add(article_id)
                if article_id in failed_ids:
                    continue
                try:
                    self._sync_article(article_id, article, state, stats, resumed_ids)
                except (AIError, ValueError) as error:
                    logger.error("Article %s failed: %s", article_id, error)
                    stats["failed"] += 1
            state["last_run"] = {
                **stats, "status": "failure" if stats["failed"] else "success",
                "files_indexed": self.indexed_this_run,
                "files_skipped": stats["skipped"], "provider_chunks_embedded": None,
                "estimated_chunks": self.estimated_chunks_this_run,
                "estimated_chunk_files": self.estimated_chunk_files_this_run,
            }
            self._save(state)
            logger.info("Sync status=%s added=%s updated=%s skipped=%s failed=%s files_indexed=%s estimated_chunks=%s estimated_chunk_files=%s provider_chunks=unknown",
                        state["last_run"]["status"],
                        *[stats[key] for key in ("added", "updated", "skipped", "failed")],
                        self.indexed_this_run, self.estimated_chunks_this_run,
                        self.estimated_chunk_files_this_run)
            return not stats["failed"], stats

    def _sync_article(
        self, article_id: str, article: Dict[str, Any], state: Dict[str, Any],
        stats: Dict[str, int], resumed_ids: set,
    ) -> None:
        markdown = article.get("markdown_content")
        if markdown is None:
            if not isinstance(article.get("body") or "", str):
                raise ValueError("Article body must be HTML text.")
            markdown = self.normalizer.normalize(article)
        if not isinstance(markdown, str):
            raise ValueError("Markdown content must be text.")
        title = str(article.get("title") or "Untitled")
        source_url = article.get("source_url") or article.get("html_url") or ""
        filename = article.get("filename") or self.normalizer.article_filename(article)
        if not isinstance(filename, str) or Path(filename).name != filename or not filename.endswith(".md"):
            raise ValueError("Invalid Markdown filename.")
        self.estimated_chunks_this_run += self.estimate_chunks(markdown)
        self.estimated_chunk_files_this_run += 1
        checksum = self.content_checksum(markdown, title, source_url)
        old = state["articles"].get(article_id, {})
        remote_name = old.get("document_name")
        remote = None
        if self.ai_client and remote_name:
            if not remote_name.startswith(self.vector_store_id + "/documents/"):
                raise StateError("Document belongs to a different store.")
            try:
                remote = self.ai_client.get_document(remote_name)
                if remote.get("state") == "STATE_PENDING":
                    remote = self.ai_client.wait_document(remote_name)
            except AIError as error:
                if error.status_code != 404:
                    raise
        # Adopt the already-indexed P3 payload only when its exact bytes match,
        # metadata matches and the remote document is ACTIVE: no mass re-upload.
        if (old.get("hash_version") is None and remote
                and remote.get("state") == "STATE_ACTIVE"
                and isinstance(old.get("checksum"), str)
                and old.get("checksum") in (self.calculate_checksum(markdown),
                                             article.get("legacy_file_checksum"))
                and old.get("title") == title and old.get("source_url") == source_url):
            old.update(checksum=checksum, hash_version=HASH_VERSION)
            self._save(state)
        unchanged = old.get("checksum") == checksum and old.get("hash_version") == HASH_VERSION
        active = remote and remote.get("state") == "STATE_ACTIVE"
        if unchanged and (not self.ai_client or active):
            if article_id not in resumed_ids:
                stats["skipped"] += 1
            return
        entry = {
            "id": article_id, "title": title, "source_url": source_url,
            "filename": filename, "checksum": checksum, "hash_version": HASH_VERSION,
        }
        action = "updated" if old else "added"
        if self.ai_client:
            recovered = self.ai_client.find_document(self.vector_store_id, article_id, checksum)
            state["pending_operations"][article_id] = {
                "phase": "prepared", "action": action, "entry": entry,
                "markdown": markdown, "old_document": remote_name if remote else None,
            }
            if recovered:
                pending = state["pending_operations"][article_id]
                pending.update(phase="indexed", new_document=recovered,
                               action="updated" if remote and remote_name != recovered else "skipped")
            self._save(state)
            action = self._resume(article_id, state)
        else:
            (self.markdown_dir / filename).write_text(markdown, encoding="utf-8")
            state["articles"][article_id] = entry
            self._save(state)
        stats[action] += 1
