"""Atomic JSON checkpoints and a process lock released automatically on crashes."""

import json
import os
import tempfile
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Dict, Iterator


class StateError(ValueError):
    pass


class StateManager:
    def __init__(self, state_file_path: str) -> None:
        self.state_file_path = Path(state_file_path)

    def load_state(self) -> Dict[str, Any]:
        if not self.state_file_path.exists():
            return {"articles": {}}
        try:
            state = json.loads(self.state_file_path.read_text(encoding="utf-8-sig"))
        except (ValueError, UnicodeError) as error:
            raise StateError("Invalid state JSON; restore a checkpoint, do not reset it.") from error
        if not isinstance(state, dict) or not isinstance(state.get("articles"), dict):
            raise StateError("State must contain an articles object.")
        if state.get("schema_version") not in (None, 2):
            raise StateError("Unsupported state schema.")
        if not isinstance(state.get("pending_operations", {}), dict):
            raise StateError("Invalid operation journal.")
        if any(not str(key).isdigit() or not isinstance(value, dict)
               for key, value in state["articles"].items()):
            raise StateError("Invalid article state.")
        for key, pending in state.get("pending_operations", {}).items():
            if (not str(key).isdigit() or not isinstance(pending, dict)
                    or pending.get("phase") not in ("prepared", "uploaded", "importing", "indexed", "cleanup")
                    or not isinstance(pending.get("entry"), dict)):
                raise StateError("Invalid pending operation.")
            filename = pending["entry"].get("filename", "")
            if not filename or Path(filename).name != filename:
                raise StateError("Invalid pending Markdown filename.")
        return state

    def save_state(self, state: Dict[str, Any]) -> None:
        path = self.state_file_path
        path.parent.mkdir(parents=True, exist_ok=True)
        descriptor, temporary = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=path.parent)
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as handle:
                json.dump(state, handle, indent=2, ensure_ascii=False)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, path)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)

    @contextmanager
    def locked(self) -> Iterator[None]:
        path = self.state_file_path.with_suffix(self.state_file_path.suffix + ".lock")
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a+b") as handle:
            if handle.tell() == 0:
                handle.write(b"0")
                handle.flush()
            handle.seek(0)
            try:
                if os.name == "nt":
                    import msvcrt
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as error:
                raise StateError("Another sync owns this checkpoint; retry later.") from error
            try:
                yield
            finally:
                handle.seek(0)
                if os.name == "nt":
                    msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
