"""Manifest adapter for the shared delta coordinator."""

import os
import hashlib
from pathlib import Path
from typing import Any, Dict, Optional

from src.ai_integration.client import AIClient, AIError
from src.ingestion.normalizer import HtmlNormalizer
from src.synchronization.coordinator import SyncCoordinator
from src.synchronization.state_manager import StateManager

PROJECT_ROOT = Path(__file__).resolve().parents[2]
STATE_PATH = PROJECT_ROOT / "data/state/file_search.json"


def data_directory() -> Path:
    return Path(os.getenv("DATA_DIR") or PROJECT_ROOT / "data").resolve()


def knowledge_state_path() -> Path:
    return data_directory() / "state/file_search.json"


def read_knowledge(path: Optional[Path] = None) -> Dict[str, Any]:
    return StateManager(str(path or knowledge_state_path())).load_state()


def _save(state: Dict[str, Any], path: Path) -> None:
    StateManager(str(path)).save_state(state)


def index_manifest(
    client: AIClient, manifest_path: Path, state_path: Optional[Path] = None, limit: int = 0
) -> Dict[str, Any]:
    import json
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    entries = manifest["articles"]
    if (manifest.get("status") != "success" or not isinstance(entries, list)
            or len({entry["id"] for entry in entries}) < 30):
        raise ValueError("A successful manifest with >=30 unique articles is required.")
    if limit < 0:
        raise ValueError("limit must be nonnegative")
    if limit:
        entries = entries[:limit]
    articles = []
    for entry in entries:
        filename = entry["filename"]
        if Path(filename).name != filename or not filename.endswith(".md"):
            raise ValueError("Invalid Markdown filename.")
        path = manifest_path.parent / "markdown" / filename
        markdown = path.read_text(encoding="utf-8")
        articles.append({**entry, "markdown_content": markdown,
                         "legacy_file_checksum": hashlib.sha256(path.read_bytes()).hexdigest()})
    manager = StateManager(str(state_path or knowledge_state_path()))
    coordinator = SyncCoordinator(
        manager, HtmlNormalizer(), str(manifest_path.parent / "markdown"),
        ai_client=client, vector_store_id=os.getenv("FILE_SEARCH_STORE_NAME") or None,
    )
    success, _ = coordinator.sync(articles)
    if not success:
        raise AIError("Synchronization has failed articles; journal saved for retry.")
    return manager.load_state()
