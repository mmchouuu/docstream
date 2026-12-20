"""Prepare/validate cloud checkpoints without loading the Gemini credential."""

import argparse
import json
import os
import re
from pathlib import Path
from typing import Any, Dict

from src.synchronization.state_manager import StateManager


def validate(state: Dict[str, Any]) -> None:
    store = state.get("store_name", "")
    if (state.get("schema_version") != 2 or state.get("provider") != "gemini"
            or not isinstance(store, str) or not re.fullmatch(r"fileSearchStores/[\w-]+", store)):
        raise ValueError("A Gemini schema-v2 checkpoint is required.")
    articles = state.get("articles")
    if not isinstance(articles, dict) or len(articles) < 30:
        raise ValueError("Seed a checkpoint with at least 30 indexed articles.")
    if any(not str(item.get("document_name", "")).startswith(store + "/documents/")
           for item in articles.values()):
        raise ValueError("Checkpoint document mappings do not match the store.")


def prepare(data_dir: Path, restored: bool = False) -> Dict[str, Any]:
    manager = StateManager(str(data_dir / "state/file_search.json"))
    if manager.state_file_path.exists():
        state = manager.load_state()
        validate(state)
        return state
    if restored:
        raise ValueError("Downloaded artifact is missing its checkpoint; refusing bootstrap.")
    raw = os.getenv("BOOTSTRAP_STATE_JSON")
    if not raw:
        raise ValueError("First run: add DOCSTREAM_STATE_JSON from data/state/file_search.json to Actions secrets.")
    state = json.loads(raw)
    if not isinstance(state, dict):
        raise ValueError("Bootstrap checkpoint must be a JSON object.")
    validate(state)
    if state.get("pending_operations"):
        raise ValueError("Bootstrap must use a clean checkpoint; finish pending operations locally.")
    manager.save_state(state)
    return manager.load_state()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("prepare", "validate", "summary"))
    parser.add_argument("--data-dir", type=Path, default=Path("runtime-data"))
    args = parser.parse_args()
    try:
        manager = StateManager(str(args.data_dir / "state/file_search.json"))
        if args.mode == "prepare":
            state = prepare(args.data_dir, os.getenv("CHECKPOINT_RESTORED") == "true")
            print(f"Checkpoint ready: {len(state['articles'])} documents")
        elif args.mode == "validate":
            validate(manager.load_state())
            print("Checkpoint valid; retain it even when synchronization failed.")
        else:
            lines = ["# Daily support sync", "", "Job: " + os.getenv("JOB_STATUS", "local")]
            if os.getenv("SYNC_OUTCOME") == "success":
                state = manager.load_state()
                for key in ("added", "updated", "skipped", "failed"):
                    lines.append(f"- {key}: {state.get('last_run', {}).get(key, 'unknown')}")
            else:
                lines.append("Synchronization did not complete; see logs and retained checkpoint.")
            summary = "\n".join(lines) + "\n"
            print(summary)
            if os.getenv("GITHUB_STEP_SUMMARY"):
                with Path(os.environ["GITHUB_STEP_SUMMARY"]).open("a", encoding="utf-8") as output:
                    output.write(summary)
    except (ValueError, OSError) as error:
        raise SystemExit(str(error))


if __name__ == "__main__":
    main()
