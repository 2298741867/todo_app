"""Unit tests for todo_app.service."""

from __future__ import annotations

import csv
import json
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

from todo_app.models import Priority, Recurrence, Status, TodoValidationError
from todo_app.service import TodoNotFoundError, TodoService
from todo_app.storage import StorageError, TodoStorage


class TestTodoService(unittest.TestCase):
    """Tests for TodoService business logic."""

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.storage_file = Path(self.temp_dir.name) / "todos.json"
        self.storage = TodoStorage(self.storage_file)
        self.service = TodoService(self.storage)

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def test_default_storage_initialization(self) -> None:
        with patch.dict("os.environ", {"TODO_STORAGE_PATH": str(self.storage_file)}):
            svc = TodoService()
            self.assertEqual(svc.storage.path, self.storage_file.resolve())

    def test_add_and_get_todo(self) -> None:
        item = self.service.add_todo(
            title="Write documentation",
            description="Include CLI examples",
            priority="high",
            tags="docs, cli",
            due_date="2026-10-15",
            recurrence="weekly",
            subtasks=["Draft outline", "Add examples"],
        )
        self.assertEqual(item.id, 1)
        self.assertEqual(item.title, "Write documentation")
        self.assertEqual(item.description, "Include CLI examples")
        self.assertEqual(item.priority, Priority.HIGH)
        self.assertEqual(item.status, Status.PENDING)
        self.assertEqual(item.tags, ["docs", "cli"])
        self.assertEqual(item.due_date, "2026-10-15")
        self.assertEqual(item.recurrence, Recurrence.WEEKLY)
        self.assertEqual(len(item.subtasks), 2)

        fetched = self.service.get_todo(1)
        self.assertEqual(fetched, item)

        with self.assertRaises(TodoNotFoundError):
            self.service.get_todo(999)

    def test_parent_child_hierarchy_and_validation(self) -> None:
        parent = self.service.add_todo("Parent task")
        child = self.service.add_todo("Child task", parent_id=parent.id)
        grandchild = self.service.add_todo("Grandchild task", parent_id=child.id)

        self.assertEqual(child.parent_id, parent.id)
        children = self.service.get_subtasks(parent.id)
        self.assertEqual([c.id for c in children], [child.id])

        with self.assertRaises(TodoNotFoundError):
            self.service.get_subtasks(999)

        # Invalid parent_id on add
        with self.assertRaises(TodoValidationError):
            self.service.add_todo("Bad parent type", parent_id=0)
        with self.assertRaises(TodoNotFoundError):
            self.service.add_todo("Missing parent", parent_id=999)

        # Self-parent and cycle detection on update
        with self.assertRaises(TodoValidationError):
            self.service.update_todo(parent.id, parent_id=parent.id)
        with self.assertRaises(TodoValidationError):
            self.service.update_todo(parent.id, parent_id=grandchild.id)

        # Re-parent and clear_parent
        reparented = self.service.update_todo(grandchild.id, parent_id=parent.id)
        self.assertEqual(reparented.parent_id, parent.id)
        cleared = self.service.update_todo(grandchild.id, clear_parent=True)
        self.assertIsNone(cleared.parent_id)

    def test_recurring_task_completion_spawns_next(self) -> None:
        recurring = self.service.add_todo(
            "Pay rent",
            priority="high",
            tags=["finance"],
            due_date="2026-01-31",
            recurrence="monthly",
            subtasks=["Check balance", "Submit transfer"],
        )
        self.service.complete_subtask(recurring.id, 1)

        completed = self.service.complete_todo(recurring.id)
        self.assertEqual(completed.status, Status.COMPLETED)

        all_items = self.service.list_todos()
        self.assertEqual(len(all_items), 2)
        next_occ = all_items[1]
        self.assertEqual(next_occ.id, 2)
        self.assertEqual(next_occ.title, "Pay rent")
        self.assertEqual(next_occ.status, Status.PENDING)
        self.assertEqual(next_occ.due_date, "2026-02-28")
        self.assertEqual(next_occ.recurrence, Recurrence.MONTHLY)
        self.assertEqual([s.completed for s in next_occ.subtasks], [False, False])

        # Updating already-completed recurring item with status=completed does not spawn again
        self.service.update_todo(recurring.id, status="completed")
        self.assertEqual(len(self.service.list_todos()), 2)

        # Update recurrence and clear_recurrence
        updated_rec = self.service.update_todo(next_occ.id, recurrence="yearly")
        self.assertEqual(updated_rec.recurrence, Recurrence.YEARLY)
        cleared_rec = self.service.update_todo(next_occ.id, clear_recurrence=True)
        self.assertIsNone(cleared_rec.recurrence)

    def test_complete_todo_cascade(self) -> None:
        with self.assertRaises(TodoNotFoundError):
            self.service.complete_todo(999, cascade=True)

        self.service.add_todo("Unrelated first task")
        parent = self.service.add_todo(
            "Release v2",
            subtasks=["Tag repo", "Publish package"],
        )
        child1 = self.service.add_todo(
            "Write changelog",
            parent_id=parent.id,
            recurrence="weekly",
            due_date="2026-04-01",
        )
        child2 = self.service.add_todo("Already done child", parent_id=parent.id)
        self.service.complete_todo(child2.id)
        grandchild = self.service.add_todo("Verify links", parent_id=child1.id)

        done_parent = self.service.complete_todo(parent.id, cascade=True)
        self.assertEqual(done_parent.status, Status.COMPLETED)
        self.assertTrue(all(s.completed for s in done_parent.subtasks))
        self.assertEqual(self.service.get_todo(child1.id).status, Status.COMPLETED)
        self.assertEqual(self.service.get_todo(grandchild.id).status, Status.COMPLETED)
        # child1 was recurring, so a 6th item should have been spawned
        self.assertEqual(len(self.service.list_todos()), 6)

    def test_embedded_subtask_crud(self) -> None:
        todo = self.service.add_todo("Build feature")
        s1 = self.service.add_subtask(todo.id, "Design schema")
        s2 = self.service.add_subtask(todo.id, "Implement logic")
        self.assertEqual((s1.id, s2.id), (1, 2))

        with self.assertRaises(TodoNotFoundError):
            self.service.add_subtask(999, "Missing todo")

        # Complete & reopen subtask
        done_s1 = self.service.complete_subtask(todo.id, s1.id)
        self.assertTrue(done_s1.completed)
        reopened_s1 = self.service.reopen_subtask(todo.id, s1.id)
        self.assertFalse(reopened_s1.completed)

        # Update subtask title only
        renamed_s2 = self.service.update_subtask(
            todo.id, s2.id, title="Implement core logic"
        )
        self.assertEqual(renamed_s2.title, "Implement core logic")

        # Invalid completed type in update_subtask
        with self.assertRaises(TodoValidationError):
            self.service.update_subtask(
                todo.id, s2.id, completed="invalid"  # type: ignore[arg-type]
            )

        with self.assertRaises(TodoNotFoundError):
            self.service.update_subtask(todo.id, 999, title="Missing sub")
        with self.assertRaises(TodoNotFoundError):
            self.service.update_subtask(999, 1, title="Missing todo")

        # Remove second subtask (iterates past s1 first)
        removed = self.service.remove_subtask(todo.id, s2.id)
        self.assertEqual(removed.id, s2.id)

        with self.assertRaises(TodoNotFoundError):
            self.service.remove_subtask(todo.id, 999)
        with self.assertRaises(TodoNotFoundError):
            self.service.remove_subtask(999, 1)

    def test_list_todos_filtering_and_sorting(self) -> None:
        t1 = self.service.add_todo(
            title="Bravo",
            description="Second alpha",
            priority="low",
            tags=["work", "backend"],
            due_date="2026-05-10",
            recurrence="daily",
            subtasks=["Check logs"],
        )
        t2 = self.service.add_todo(
            title="Alpha",
            description="First beta",
            priority="high",
            tags=["urgent"],
            due_date="2026-05-01",
            parent_id=t1.id,
        )
        t3 = self.service.add_todo(
            title="Charlie",
            description="No due date item",
            priority="medium",
            tags=["work"],
        )
        self.service.complete_todo(t1.id)
        # Note: completing t1 (which is recurring daily) spawns t4 (id=4)!
        t4 = self.service.get_todo(4)
        self.service.start_todo(t3.id)

        # Filter by status
        completed = self.service.list_todos(status="completed")
        self.assertEqual([i.id for i in completed], [t1.id])

        # Filter by priority
        high = self.service.list_todos(priority="high")
        self.assertEqual([i.id for i in high], [t2.id])

        # Filter by tag
        work = self.service.list_todos(tag="WORK")
        self.assertEqual([i.id for i in work], [t1.id, t3.id, t4.id])

        # Empty tag filter returns all
        all_empty_tag = self.service.list_todos(tag="   ")
        self.assertEqual(len(all_empty_tag), 4)

        # Filter by recurrence and recurring_only
        daily = self.service.list_todos(recurrence="daily")
        self.assertEqual([i.id for i in daily], [t1.id, t4.id])
        recurring = self.service.list_todos(recurring_only=True)
        self.assertEqual([i.id for i in recurring], [t1.id, t4.id])

        # Filter by parent_id and top_level_only
        children = self.service.list_todos(parent_id=t1.id)
        self.assertEqual([i.id for i in children], [t2.id])
        top_level = self.service.list_todos(top_level_only=True)
        self.assertEqual([i.id for i in top_level], [t1.id, t3.id, t4.id])

        # Search in title, description, tags, and subtasks
        self.assertEqual(
            [i.id for i in self.service.list_todos(search="charlie")], [t3.id]
        )
        self.assertEqual(
            [i.id for i in self.service.list_todos(search="first beta")], [t2.id]
        )
        self.assertEqual(
            [i.id for i in self.service.list_todos(search="backend")], [t1.id, t4.id]
        )
        self.assertEqual(
            [i.id for i in self.service.list_todos(search="check logs")],
            [t1.id, t4.id],
        )
        self.assertEqual(len(self.service.list_todos(search="   ")), 4)

        # Overdue only (t1 is completed so not overdue; t2 is pending with 2026-05-01)
        overdue = self.service.list_todos(
            overdue_only=True, reference_date=date(2026, 5, 5)
        )
        self.assertEqual([i.id for i in overdue], [t2.id])

        # Due date exact and range filters (including natural-language dates and blank strings)
        ref_may = date(2026, 5, 1)
        due_exact = self.service.list_todos(due_date="today", reference_date=ref_may)
        self.assertEqual([i.id for i in due_exact], [t2.id])
        self.assertEqual(len(self.service.list_todos(due_date="   ")), 4)

        due_before = self.service.list_todos(
            due_before="2026-05-10", reference_date=ref_may
        )
        self.assertEqual([i.id for i in due_before], [t1.id, t2.id])
        self.assertEqual(len(self.service.list_todos(due_before="   ")), 4)

        due_after = self.service.list_todos(
            due_after="+9d", reference_date=ref_may
        )
        self.assertEqual([i.id for i in due_after], [t1.id, t4.id])
        self.assertEqual(len(self.service.list_todos(due_after="   ")), 4)

        # Sorting
        by_title = self.service.list_todos(sort_by="title")
        self.assertEqual(
            [i.title for i in by_title], ["Alpha", "Bravo", "Bravo", "Charlie"]
        )

        by_prio_desc = self.service.list_todos(sort_by="priority", reverse=True)
        self.assertEqual([i.id for i in by_prio_desc], [t2.id, t3.id, t4.id, t1.id])

        by_due = self.service.list_todos(sort_by="due_date")
        self.assertEqual([i.id for i in by_due], [t2.id, t1.id, t4.id, t3.id])

        by_created = self.service.list_todos(sort_by="created_at")
        self.assertEqual([i.id for i in by_created], [t1.id, t2.id, t3.id, t4.id])

        by_status = self.service.list_todos(sort_by="status")
        self.assertEqual([i.id for i in by_status], [t1.id, t3.id, t2.id, t4.id])

        with self.assertRaises(TodoValidationError):
            self.service.list_todos(sort_by="nonexistent")

    def test_update_and_lifecycle_transitions(self) -> None:
        item = self.service.add_todo(
            title="Initial",
            description="Desc",
            priority="low",
            tags=["a"],
            due_date="2026-08-01",
        )

        updated = self.service.update_todo(
            item.id,
            title="Updated Title",
            description="Updated Desc",
            priority="high",
            status="completed",
            tags=["x", "y"],
            due_date="2026-09-01",
        )
        self.assertEqual(updated.title, "Updated Title")
        self.assertEqual(updated.description, "Updated Desc")
        self.assertEqual(updated.priority, Priority.HIGH)
        self.assertEqual(updated.status, Status.COMPLETED)
        self.assertIsNotNone(updated.completed_at)
        self.assertEqual(updated.tags, ["x", "y"])
        self.assertEqual(updated.due_date, "2026-09-01")

        # Updating already-completed item with status=completed preserves completed_at logic
        updated_again = self.service.update_todo(
            item.id, status="completed", clear_due_date=True
        )
        self.assertIsNone(updated_again.due_date)
        self.assertEqual(updated_again.status, Status.COMPLETED)

        # Reopen clears completed_at
        reopened = self.service.reopen_todo(item.id)
        self.assertEqual(reopened.status, Status.PENDING)
        self.assertIsNone(reopened.completed_at)

        # Invalid description type in update
        with self.assertRaises(TodoValidationError):
            self.service.update_todo(item.id, description=123)  # type: ignore[arg-type]

        # Non-existent ID
        with self.assertRaises(TodoNotFoundError):
            self.service.update_todo(999, title="Missing")

    def test_delete_and_clear_completed(self) -> None:
        t1 = self.service.add_todo("Task 1")
        t2 = self.service.add_todo("Task 2", parent_id=t1.id)
        t3 = self.service.add_todo("Task 3")

        # Deleting t1 without cascade clears parent_id on t2
        removed = self.service.delete_todo(t1.id, cascade=False)
        self.assertEqual(removed.id, t1.id)
        self.assertIsNone(self.service.get_todo(t2.id).parent_id)

        with self.assertRaises(TodoNotFoundError):
            self.service.delete_todo(t1.id)

        # Next added item should not reuse IDs 1..3
        t4 = self.service.add_todo("Task 4")
        self.assertEqual(t4.id, 4)
        t5 = self.service.add_todo("Task 5 child of 4", parent_id=t4.id)
        t6 = self.service.add_todo("Task 6 grandchild of 4", parent_id=t5.id)

        # Cascade delete t4 removes t4, t5, t6
        self.service.delete_todo(t4.id, cascade=True)
        self.assertEqual([i.id for i in self.service.list_todos()], [t2.id, t3.id])

        # Clear completed when none completed
        self.assertEqual(self.service.clear_completed(), 0)

        # Add child under t2 and child under t3, then complete t2
        t7 = self.service.add_todo("Child of completed t2", parent_id=t2.id)
        t8 = self.service.add_todo("Child of pending t3", parent_id=t3.id)
        self.service.complete_todo(t2.id)
        self.assertEqual(self.service.clear_completed(), 1)
        self.assertIsNone(self.service.get_todo(t7.id).parent_id)
        self.assertEqual(self.service.get_todo(t8.id).parent_id, t3.id)

    def test_get_stats(self) -> None:
        empty_stats = self.service.get_stats()
        self.assertEqual(empty_stats["total"], 0)
        self.assertEqual(empty_stats["completion_rate"], 0.0)

        t1 = self.service.add_todo(
            "One",
            priority="high",
            tags=["work", "urgent"],
            due_date="2026-01-01",
            recurrence="weekly",
            subtasks=["Sub A", "Sub B"],
        )
        self.service.complete_subtask(t1.id, 1)
        t2 = self.service.add_todo("Two", priority="medium", tags=["work"])
        t3 = self.service.add_todo("Three", priority="low")
        self.service.start_todo(t2.id)
        self.service.complete_todo(t3.id)

        stats = self.service.get_stats(reference_date=date(2026, 6, 1))
        self.assertEqual(stats["total"], 3)
        self.assertEqual(stats["pending"], 1)
        self.assertEqual(stats["in_progress"], 1)
        self.assertEqual(stats["completed"], 1)
        self.assertEqual(stats["overdue"], 1)
        self.assertEqual(stats["recurring"], 1)
        self.assertEqual(stats["subtasks_total"], 2)
        self.assertEqual(stats["subtasks_completed"], 1)
        self.assertEqual(stats["completion_rate"], 33.3)
        self.assertEqual(stats["by_priority"], {"low": 1, "medium": 1, "high": 1})
        self.assertEqual(stats["by_tag"], {"urgent": 1, "work": 2})

    def test_export_and_import_todos(self) -> None:
        parent = self.service.add_todo(
            "Export parent",
            description="Details",
            priority="high",
            tags=["exp"],
            due_date="2026-11-11",
            recurrence="monthly",
            subtasks=["Step 1"],
        )
        self.service.add_todo("Export child", parent_id=parent.id)

        json_out = Path(self.temp_dir.name) / "export.json"
        csv_out = Path(self.temp_dir.name) / "export.csv"

        count_json = self.service.export_todos(json_out, fmt="json")
        self.assertEqual(count_json, 2)
        self.assertTrue(json_out.exists())

        count_csv = self.service.export_todos(csv_out, fmt="CSV")
        self.assertEqual(count_csv, 2)
        with csv_out.open("r", encoding="utf-8") as f:
            rows = list(csv.DictReader(f))
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["title"], "Export parent")
        self.assertEqual(rows[0]["recurrence"], "monthly")
        self.assertEqual(rows[1]["parent_id"], str(parent.id))

        with self.assertRaises(TodoValidationError):
            self.service.export_todos(json_out, fmt="xml")

        # Export OSError
        blocker = Path(self.temp_dir.name) / "blocker"
        blocker.write_text("x", encoding="utf-8")
        with self.assertRaises(StorageError):
            self.service.export_todos(blocker / "sub" / "out.json", fmt="json")

        # Import from exported JSON list (remaps parent_id from 1 -> 3)
        imported_count = self.service.import_todos(json_out)
        self.assertEqual(imported_count, 2)
        all_items = self.service.list_todos()
        self.assertEqual(len(all_items), 4)
        self.assertEqual(all_items[2].id, 3)
        self.assertEqual(all_items[3].id, 4)
        self.assertEqual(all_items[3].parent_id, 3)

        # Import item referencing existing storage ID and item referencing unknown parent_id
        custom_import = Path(self.temp_dir.name) / "custom_import.json"
        custom_import.write_text(
            json.dumps(
                [
                    {"title": "Links to existing #1", "parent_id": 1},
                    {"title": "Links to unknown #999", "parent_id": 999},
                ]
            ),
            encoding="utf-8",
        )
        self.assertEqual(self.service.import_todos(custom_import), 2)
        self.assertEqual(self.service.get_todo(5).parent_id, 1)
        self.assertIsNone(self.service.get_todo(6).parent_id)

        # Import from storage file format (dict with 'todos' key)
        imported_from_storage = self.service.import_todos(self.storage_file)
        self.assertEqual(imported_from_storage, 6)

        # Import empty list
        empty_json = Path(self.temp_dir.name) / "empty.json"
        empty_json.write_text("[]", encoding="utf-8")
        self.assertEqual(self.service.import_todos(empty_json), 0)

    def test_import_errors(self) -> None:
        missing = Path(self.temp_dir.name) / "missing.json"
        with self.assertRaises(StorageError):
            self.service.import_todos(missing)

        dir_path = Path(self.temp_dir.name) / "adir"
        dir_path.mkdir()
        with self.assertRaises(StorageError):
            self.service.import_todos(dir_path)

        bad_json = Path(self.temp_dir.name) / "bad.json"
        bad_json.write_text("{invalid", encoding="utf-8")
        with self.assertRaises(StorageError):
            self.service.import_todos(bad_json)

        bad_root = Path(self.temp_dir.name) / "bad_root.json"
        bad_root.write_text(json.dumps({"other": 1}), encoding="utf-8")
        with self.assertRaises(StorageError):
            self.service.import_todos(bad_root)

        bad_todos_field = Path(self.temp_dir.name) / "bad_todos.json"
        bad_todos_field.write_text(json.dumps({"todos": "not-list"}), encoding="utf-8")
        with self.assertRaises(StorageError):
            self.service.import_todos(bad_todos_field)

        bad_entry = Path(self.temp_dir.name) / "bad_entry.json"
        bad_entry.write_text(json.dumps([{"no_title": 1}]), encoding="utf-8")
        with self.assertRaises(TodoValidationError):
            self.service.import_todos(bad_entry)

        cycle_import = Path(self.temp_dir.name) / "cycle.json"
        cycle_import.write_text(
            json.dumps(
                [
                    {"id": 1, "title": "A", "parent_id": 2},
                    {"id": 2, "title": "B", "parent_id": 1},
                ]
            ),
            encoding="utf-8",
        )
        with self.assertRaises(TodoValidationError):
            self.service.import_todos(cycle_import)
        self.assertEqual(self.service.list_todos(), [])
