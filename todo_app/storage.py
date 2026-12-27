"""Persistent JSON storage for the CLI Todo application."""

from __future__ import annotations

import json
import os
import tempfile
import threading
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from pathlib import Path
from typing import Any

from todo_app.models import TodoItem, TodoValidationError

try:
    import fcntl
except ImportError:  # pragma: no cover - Windows fallback uses the thread lock only
    fcntl = None  # type: ignore[assignment]

DEFAULT_STORAGE_ENV = "TODO_STORAGE_PATH"
DEFAULT_STORAGE_FILENAME = ".todo_app.json"


class StorageError(RuntimeError):
    """Raised when reading or writing the todo storage fails."""


class TodoStorage:
    """Manages loading and saving TodoItems to a JSON file."""

    def __init__(self, path: str | Path | None = None) -> None:
        if path is not None:
            self.path = Path(path).expanduser().resolve()
        else:
            env_path = os.environ.get(DEFAULT_STORAGE_ENV)
            if env_path:
                self.path = Path(env_path).expanduser().resolve()
            else:
                self.path = (Path.home() / DEFAULT_STORAGE_FILENAME).resolve()
        self._thread_lock = threading.RLock()
        self._lock_depth = 0

    @property
    def lock_path(self) -> Path:
        """Return the sidecar lock-file path used for cross-process exclusion."""
        return self.path.with_name(self.path.name + ".lock")

    @contextmanager
    def exclusive(self) -> Iterator[None]:
        """Hold an exclusive lock for a read-modify-write sequence.

        The lock is re-entrant for the owning thread so nested service calls
        (for example ``complete_todo`` -> ``update_todo``) do not deadlock.
        A sidecar lock file is used because ``save`` replaces the storage file.
        """
        self._thread_lock.acquire()
        try:
            if self._lock_depth > 0:
                self._lock_depth += 1
                try:
                    yield
                finally:
                    self._lock_depth -= 1
                return

            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
            except OSError as exc:
                raise StorageError(
                    f"Failed to lock storage file '{self.path}': {exc}"
                ) from exc

            with ExitStack() as stack:
                try:
                    handle = stack.enter_context(
                        self.lock_path.open("a+", encoding="utf-8")
                    )
                except OSError as exc:
                    raise StorageError(
                        f"Failed to lock storage file '{self.path}': {exc}"
                    ) from exc
                try:
                    if fcntl is not None:
                        fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
                except OSError as exc:
                    raise StorageError(
                        f"Failed to lock storage file '{self.path}': {exc}"
                    ) from exc
                self._lock_depth = 1
                try:
                    yield
                finally:
                    self._lock_depth = 0
                    if fcntl is not None:
                        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        finally:
            self._thread_lock.release()

    def load(self) -> tuple[list[TodoItem], int]:
        """Load todos and next_id from disk.

        Returns a tuple of (items, next_id). If the file does not exist yet,
        returns ([], 1).
        """
        with self.exclusive():
            return self._load_unlocked()

    def _load_unlocked(self) -> tuple[list[TodoItem], int]:
        if not self.path.exists():
            return [], 1

        try:
            raw_text = self.path.read_text(encoding="utf-8")
        except OSError as exc:
            raise StorageError(f"Failed to read storage file '{self.path}': {exc}") from exc

        if not raw_text.strip():
            return [], 1

        try:
            payload = json.loads(raw_text)
        except json.JSONDecodeError as exc:
            raise StorageError(f"Corrupted JSON in storage file '{self.path}': {exc}") from exc

        if not isinstance(payload, dict):
            raise StorageError(
                f"Invalid storage format in '{self.path}': root must be a JSON object."
            )

        raw_todos = payload.get("todos", [])
        if not isinstance(raw_todos, list):
            raise StorageError(
                f"Invalid storage format in '{self.path}': 'todos' must be a list."
            )

        items: list[TodoItem] = []
        seen_ids: set[int] = set()
        for entry in raw_todos:
            try:
                item = TodoItem.from_dict(entry)
            except TodoValidationError as exc:
                raise StorageError(
                    f"Invalid todo entry in storage file '{self.path}': {exc}"
                ) from exc
            if item.id in seen_ids:
                raise StorageError(
                    f"Duplicate todo id {item.id} found in storage file '{self.path}'."
                )
            seen_ids.add(item.id)
            items.append(item)

        max_id = max((item.id for item in items), default=0)
        stored_next_id = payload.get("next_id", max_id + 1)
        if (
            not isinstance(stored_next_id, int)
            or isinstance(stored_next_id, bool)
            or stored_next_id < 1
        ):
            raise StorageError(
                f"Invalid 'next_id' in storage file '{self.path}': must be a positive integer."
            )
        next_id = max(stored_next_id, max_id + 1)
        return items, next_id

    def save(self, items: list[TodoItem], next_id: int) -> None:
        """Atomically save todos and next_id to disk."""
        with self.exclusive():
            self._save_unlocked(items, next_id)

    def _save_unlocked(self, items: list[TodoItem], next_id: int) -> None:
        max_id = max((item.id for item in items), default=0)
        effective_next_id = max(next_id, max_id + 1)
        payload: dict[str, Any] = {
            "version": 1,
            "next_id": effective_next_id,
            "todos": [item.to_dict() for item in items],
        }
        serialized = json.dumps(payload, indent=2, ensure_ascii=False) + "\n"
        temp_name: str | None = None

        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            fd, temp_name = tempfile.mkstemp(
                prefix=self.path.name + ".",
                suffix=".tmp",
                dir=self.path.parent,
            )
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(serialized)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp_name, self.path)
            temp_name = None
        except OSError as exc:
            raise StorageError(f"Failed to write storage file '{self.path}': {exc}") from exc
        finally:
            if temp_name is not None:
                try:
                    os.unlink(temp_name)
                except OSError:
                    pass
