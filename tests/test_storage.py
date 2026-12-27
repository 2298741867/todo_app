"""Unit tests for todo_app.storage."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from todo_app.models import TodoItem
from todo_app.storage import (
    DEFAULT_STORAGE_ENV,
    DEFAULT_STORAGE_FILENAME,
    StorageError,
    TodoStorage,
)


class TestTodoStorage(unittest.TestCase):
    """Tests for TodoStorage."""

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.storage_file = Path(self.temp_dir.name) / "todos.json"

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def test_init_paths(self) -> None:
        # Explicit path
        s1 = TodoStorage(self.storage_file)
        self.assertEqual(s1.path, self.storage_file.resolve())

        # Environment variable path
        with patch.dict(os.environ, {DEFAULT_STORAGE_ENV: str(self.storage_file)}):
            s2 = TodoStorage()
            self.assertEqual(s2.path, self.storage_file.resolve())

        # Default home path
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop(DEFAULT_STORAGE_ENV, None)
            s3 = TodoStorage()
            self.assertEqual(
                s3.path, (Path.home() / DEFAULT_STORAGE_FILENAME).resolve()
            )

    def test_load_missing_or_empty_file(self) -> None:
        storage = TodoStorage(self.storage_file)
        items, next_id = storage.load()
        self.assertEqual(items, [])
        self.assertEqual(next_id, 1)

        self.storage_file.write_text("   \n  ", encoding="utf-8")
        items, next_id = storage.load()
        self.assertEqual(items, [])
        self.assertEqual(next_id, 1)

    def test_save_and_load_roundtrip(self) -> None:
        storage = TodoStorage(self.storage_file)
        todo1 = TodoItem(id=1, title="Task 1")
        todo2 = TodoItem(id=5, title="Task 5")
        storage.save([todo1, todo2], next_id=3)

        loaded, next_id = storage.load()
        self.assertEqual(loaded, [todo1, todo2])
        self.assertEqual(next_id, 6)  # max(5 + 1, 3)

    def test_load_corrupted_json(self) -> None:
        self.storage_file.write_text("{bad json", encoding="utf-8")
        storage = TodoStorage(self.storage_file)
        with self.assertRaises(StorageError):
            storage.load()

    def test_load_invalid_root_type(self) -> None:
        self.storage_file.write_text("[1, 2, 3]", encoding="utf-8")
        storage = TodoStorage(self.storage_file)
        with self.assertRaises(StorageError):
            storage.load()

    def test_load_invalid_todos_list(self) -> None:
        self.storage_file.write_text(
            json.dumps({"todos": "not a list"}), encoding="utf-8"
        )
        storage = TodoStorage(self.storage_file)
        with self.assertRaises(StorageError):
            storage.load()

    def test_load_invalid_todo_entry(self) -> None:
        self.storage_file.write_text(
            json.dumps({"todos": [{"id": -1, "title": "Bad"}]}), encoding="utf-8"
        )
        storage = TodoStorage(self.storage_file)
        with self.assertRaises(StorageError):
            storage.load()

    def test_load_duplicate_ids(self) -> None:
        self.storage_file.write_text(
            json.dumps(
                {
                    "todos": [
                        {"id": 1, "title": "First"},
                        {"id": 1, "title": "Second"},
                    ]
                }
            ),
            encoding="utf-8",
        )
        storage = TodoStorage(self.storage_file)
        with self.assertRaises(StorageError):
            storage.load()

    def test_load_invalid_next_id(self) -> None:
        for bad_next in (0, -5, "abc", True):
            self.storage_file.write_text(
                json.dumps({"next_id": bad_next, "todos": []}), encoding="utf-8"
            )
            storage = TodoStorage(self.storage_file)
            with self.assertRaises(StorageError):
                storage.load()

    def test_load_read_os_error(self) -> None:
        # Make path a directory so read_text raises OSError/IsADirectoryError
        self.storage_file.mkdir()
        storage = TodoStorage(self.storage_file)
        with self.assertRaises(StorageError):
            storage.load()

    def test_save_write_os_error(self) -> None:
        # Create a file where parent directory is expected
        blocker = Path(self.temp_dir.name) / "blocker"
        blocker.write_text("file", encoding="utf-8")
        impossible_path = blocker / "subdir" / "todos.json"
        storage = TodoStorage(impossible_path)
        with self.assertRaises(StorageError):
            storage.save([], 1)

    def test_exclusive_lock_is_reentrant(self) -> None:
        storage = TodoStorage(self.storage_file)
        with storage.exclusive():
            storage.save([TodoItem(id=1, title="Locked")], 2)
            items, next_id = storage.load()
        self.assertEqual(len(items), 1)
        self.assertEqual(next_id, 2)
        self.assertTrue(storage.lock_path.exists())

    def test_concurrent_service_adds_do_not_lose_writes(self) -> None:
        from concurrent.futures import ThreadPoolExecutor

        from todo_app.service import TodoService

        service = TodoService(TodoStorage(self.storage_file))

        def add_one(index: int) -> int:
            return service.add_todo(f"Task {index}").id

        with ThreadPoolExecutor(max_workers=8) as pool:
            ids = list(pool.map(add_one, range(30)))

        items = service.list_todos()
        self.assertEqual(len(items), 30)
        self.assertEqual(sorted(ids), list(range(1, 31)))
        self.assertEqual(sorted(item.id for item in items), list(range(1, 31)))
