"""Persistent JSON storage for the CLI Todo application."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from todo_app.models import TodoItem, TodoValidationError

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

    def load(self) -> tuple[list[TodoItem], int]:
        """Load todos and next_id from disk.

        Returns a tuple of (items, next_id). If the file does not exist yet,
        returns ([], 1).
        """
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
        max_id = max((item.id for item in items), default=0)
        effective_next_id = max(next_id, max_id + 1)
        payload: dict[str, Any] = {
            "version": 1,
            "next_id": effective_next_id,
            "todos": [item.to_dict() for item in items],
        }
        serialized = json.dumps(payload, indent=2, ensure_ascii=False) + "\n"

        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temp_path = self.path.with_suffix(self.path.suffix + ".tmp")
            temp_path.write_text(serialized, encoding="utf-8")
            temp_path.replace(self.path)
        except OSError as exc:
            raise StorageError(f"Failed to write storage file '{self.path}': {exc}") from exc
