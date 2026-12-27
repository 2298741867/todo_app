"""Business logic service layer for the CLI Todo application."""

from __future__ import annotations

import csv
import json
from collections.abc import Callable
from datetime import date
from functools import wraps
from pathlib import Path
from typing import Any, TypeVar

from todo_app.models import (
    Priority,
    Recurrence,
    Status,
    Subtask,
    TodoItem,
    TodoValidationError,
    advance_due_date,
    normalize_subtasks,
    normalize_tags,
    utc_now_iso,
    validate_due_date,
    validate_recurrence,
    validate_title,
)
from todo_app.storage import StorageError, TodoStorage

VALID_SORT_FIELDS = ("id", "priority", "due_date", "created_at", "title", "status")

F = TypeVar("F", bound=Callable[..., Any])


class TodoNotFoundError(LookupError):
    """Raised when a requested todo item or subtask ID does not exist."""


def _with_storage_lock(method: F) -> F:
    """Serialize a service method against concurrent readers and writers."""

    @wraps(method)
    def wrapper(self: TodoService, *args: Any, **kwargs: Any) -> Any:
        with self.storage.exclusive():
            return method(self, *args, **kwargs)

    return wrapper  # type: ignore[return-value]


def _validate_parent_id(
    items: list[TodoItem], parent_id: int, current_id: int | None = None
) -> int:
    """Validate that parent_id is a positive int, exists in items, and introduces no cycle."""
    if not isinstance(parent_id, int) or isinstance(parent_id, bool) or parent_id < 1:
        raise TodoValidationError("Parent id must be a positive integer.")
    if current_id is not None and parent_id == current_id:
        raise TodoValidationError("A todo item cannot be its own parent.")

    by_id = {item.id: item for item in items}
    if parent_id not in by_id:
        raise TodoNotFoundError(f"Parent todo #{parent_id} not found.")

    if current_id is not None:
        visited: set[int] = {current_id}
        cursor: int | None = parent_id
        while cursor is not None:
            if cursor in visited:
                raise TodoValidationError("Circular parent relationship detected.")
            visited.add(cursor)
            parent_obj = by_id.get(cursor)
            cursor = parent_obj.parent_id if parent_obj else None

    return parent_id


def _assert_no_parent_cycles(items: list[TodoItem]) -> None:
    """Raise TodoValidationError if any parent chain contains a cycle."""
    by_id = {item.id: item for item in items}
    for item in items:
        visited: set[int] = set()
        cursor: int | None = item.id
        while cursor is not None:
            if cursor in visited:
                raise TodoValidationError("Circular parent relationship detected.")
            visited.add(cursor)
            parent_obj = by_id.get(cursor)
            cursor = parent_obj.parent_id if parent_obj else None


def _spawn_recurring_occurrence(
    item: TodoItem,
    next_id: int,
    now: str,
    reference_date: date | None = None,
) -> TodoItem:
    """Create the next pending TodoItem occurrence for a completed recurring item."""
    assert item.recurrence is not None
    next_due = advance_due_date(
        item.due_date, item.recurrence, reference_date=reference_date
    )
    reset_subtasks = [
        Subtask(id=s.id, title=s.title, completed=False) for s in item.subtasks
    ]
    return TodoItem(
        id=next_id,
        title=item.title,
        description=item.description,
        priority=item.priority,
        status=Status.PENDING,
        tags=list(item.tags),
        due_date=next_due,
        recurrence=item.recurrence,
        parent_id=item.parent_id,
        subtasks=reset_subtasks,
        created_at=now,
        updated_at=now,
    )


class TodoService:
    """Provides high-level operations for managing todo items."""

    def __init__(self, storage: TodoStorage | None = None) -> None:
        self.storage = storage or TodoStorage()

    @_with_storage_lock
    def add_todo(
        self,
        title: str,
        description: str = "",
        priority: str | Priority = Priority.MEDIUM,
        tags: list[str] | str | None = None,
        due_date: str | None = None,
        recurrence: str | Recurrence | None = None,
        parent_id: int | None = None,
        subtasks: list[Subtask | dict[str, Any] | str] | None = None,
        reference_date: date | None = None,
    ) -> TodoItem:
        """Create and persist a new TodoItem."""
        items, next_id = self.storage.load()
        if parent_id is not None:
            _validate_parent_id(items, parent_id)
        now = utc_now_iso()
        resolved_due = validate_due_date(due_date, reference_date=reference_date)
        new_item = TodoItem(
            id=next_id,
            title=title,
            description=description,
            priority=Priority.from_str(priority),
            status=Status.PENDING,
            tags=normalize_tags(tags),
            due_date=resolved_due,
            recurrence=validate_recurrence(recurrence),
            parent_id=parent_id,
            subtasks=normalize_subtasks(subtasks),
            created_at=now,
            updated_at=now,
        )
        items.append(new_item)
        self.storage.save(items, next_id + 1)
        return new_item

    @_with_storage_lock
    def get_todo(self, todo_id: int) -> TodoItem:
        """Retrieve a single TodoItem by ID, or raise TodoNotFoundError."""
        items, _ = self.storage.load()
        for item in items:
            if item.id == todo_id:
                return item
        raise TodoNotFoundError(f"Todo #{todo_id} not found.")

    @_with_storage_lock
    def get_subtasks(self, parent_id: int) -> list[TodoItem]:
        """Return all child TodoItems whose parent_id matches the given parent_id."""
        items, _ = self.storage.load()
        if not any(item.id == parent_id for item in items):
            raise TodoNotFoundError(f"Todo #{parent_id} not found.")
        return [item for item in items if item.parent_id == parent_id]

    @_with_storage_lock
    def list_todos(
        self,
        status: str | Status | None = None,
        priority: str | Priority | None = None,
        tag: str | None = None,
        search: str | None = None,
        overdue_only: bool = False,
        due_date: str | None = None,
        due_before: str | None = None,
        due_after: str | None = None,
        recurrence: str | Recurrence | None = None,
        recurring_only: bool = False,
        parent_id: int | None = None,
        top_level_only: bool = False,
        sort_by: str = "id",
        reverse: bool = False,
        reference_date: date | None = None,
    ) -> list[TodoItem]:
        """List todos with optional filtering and sorting."""
        if sort_by not in VALID_SORT_FIELDS:
            valid = ", ".join(VALID_SORT_FIELDS)
            raise TodoValidationError(
                f"Invalid sort field '{sort_by}'. Must be one of: {valid}"
            )

        items, _ = self.storage.load()
        filtered = list(items)

        if status is not None:
            target_status = Status.from_str(status)
            filtered = [item for item in filtered if item.status == target_status]

        if priority is not None:
            target_priority = Priority.from_str(priority)
            filtered = [item for item in filtered if item.priority == target_priority]

        if tag is not None:
            normalized_tag = tag.strip().lower()
            if normalized_tag:
                filtered = [item for item in filtered if normalized_tag in item.tags]

        if due_date is not None:
            target_due = validate_due_date(due_date, reference_date=reference_date)
            if target_due is not None:
                filtered = [item for item in filtered if item.due_date == target_due]

        if due_before is not None:
            target_before = validate_due_date(due_before, reference_date=reference_date)
            if target_before is not None:
                filtered = [
                    item
                    for item in filtered
                    if item.due_date is not None and item.due_date <= target_before
                ]

        if due_after is not None:
            target_after = validate_due_date(due_after, reference_date=reference_date)
            if target_after is not None:
                filtered = [
                    item
                    for item in filtered
                    if item.due_date is not None and item.due_date >= target_after
                ]

        if recurrence is not None:
            target_recurrence = Recurrence.from_str(recurrence)
            filtered = [
                item for item in filtered if item.recurrence == target_recurrence
            ]

        if recurring_only:
            filtered = [item for item in filtered if item.recurrence is not None]

        if parent_id is not None:
            filtered = [item for item in filtered if item.parent_id == parent_id]

        if top_level_only:
            filtered = [item for item in filtered if item.parent_id is None]

        if search is not None:
            query = search.strip().lower()
            if query:
                filtered = [
                    item
                    for item in filtered
                    if query in item.title.lower()
                    or query in item.description.lower()
                    or any(query in t for t in item.tags)
                    or any(query in s.title.lower() for s in item.subtasks)
                ]

        if overdue_only:
            filtered = [item for item in filtered if item.is_overdue(reference_date)]

        def sort_key(item: TodoItem) -> Any:
            if sort_by == "id":
                return item.id
            if sort_by == "priority":
                return (item.priority.weight, item.id)
            if sort_by == "due_date":
                # Place items without due_date at the end when sorting ascending
                return (item.due_date is None, item.due_date or "9999-99-99", item.id)
            if sort_by == "created_at":
                return (item.created_at, item.id)
            if sort_by == "title":
                return (item.title.lower(), item.id)
            return (item.status.value, item.id)

        filtered.sort(key=sort_key, reverse=reverse)
        return filtered

    @_with_storage_lock
    def update_todo(
        self,
        todo_id: int,
        title: str | None = None,
        description: str | None = None,
        priority: str | Priority | None = None,
        status: str | Status | None = None,
        tags: list[str] | str | None = None,
        due_date: str | None = None,
        clear_due_date: bool = False,
        recurrence: str | Recurrence | None = None,
        clear_recurrence: bool = False,
        parent_id: int | None = None,
        clear_parent: bool = False,
        reference_date: date | None = None,
    ) -> TodoItem:
        """Update fields of an existing TodoItem."""
        items, next_id = self.storage.load()
        for item in items:
            if item.id == todo_id:
                if title is not None:
                    item.title = validate_title(title)
                if description is not None:
                    if not isinstance(description, str):
                        raise TodoValidationError("Description must be a string.")
                    item.description = description.strip()
                if priority is not None:
                    item.priority = Priority.from_str(priority)
                if tags is not None:
                    item.tags = normalize_tags(tags)
                if clear_due_date:
                    item.due_date = None
                elif due_date is not None:
                    item.due_date = validate_due_date(
                        due_date, reference_date=reference_date
                    )

                if clear_recurrence:
                    item.recurrence = None
                elif recurrence is not None:
                    item.recurrence = validate_recurrence(recurrence)

                if clear_parent:
                    item.parent_id = None
                elif parent_id is not None:
                    item.parent_id = _validate_parent_id(
                        items, parent_id, current_id=todo_id
                    )

                now = utc_now_iso()
                if status is not None:
                    new_status = Status.from_str(status)
                    was_not_completed = item.status != Status.COMPLETED
                    if new_status == Status.COMPLETED and was_not_completed:
                        item.completed_at = now
                    elif new_status != Status.COMPLETED:
                        item.completed_at = None
                    item.status = new_status

                    if (
                        new_status == Status.COMPLETED
                        and was_not_completed
                        and item.recurrence is not None
                    ):
                        spawned = _spawn_recurring_occurrence(
                            item, next_id, now, reference_date=reference_date
                        )
                        items.append(spawned)
                        next_id += 1

                item.updated_at = now
                self.storage.save(items, next_id)
                return item

        raise TodoNotFoundError(f"Todo #{todo_id} not found.")

    def start_todo(self, todo_id: int) -> TodoItem:
        """Mark a todo item as in_progress."""
        return self.update_todo(todo_id, status=Status.IN_PROGRESS)

    @_with_storage_lock
    def complete_todo(
        self,
        todo_id: int,
        cascade: bool = False,
        reference_date: date | None = None,
    ) -> TodoItem:
        """Mark a todo item as completed.

        If the item has a recurrence interval and was not already completed,
        a new pending occurrence is automatically created with the next due date.
        If cascade is True, all embedded subtasks and descendant child TodoItems
        are also marked completed.
        """
        if not cascade:
            return self.update_todo(
                todo_id, status=Status.COMPLETED, reference_date=reference_date
            )

        items, next_id = self.storage.load()
        target: TodoItem | None = None
        for item in items:
            if item.id == todo_id:
                target = item
                break
        if target is None:
            raise TodoNotFoundError(f"Todo #{todo_id} not found.")

        # Collect target and all descendant child todos
        to_complete_ids: list[int] = [todo_id]
        idx = 0
        while idx < len(to_complete_ids):
            curr = to_complete_ids[idx]
            for candidate in items:
                if (
                    candidate.parent_id == curr
                    and candidate.id not in to_complete_ids
                ):
                    to_complete_ids.append(candidate.id)
            idx += 1

        now = utc_now_iso()
        by_id = {item.id: item for item in items}
        for cid in to_complete_ids:
            c_item = by_id[cid]
            for sub in c_item.subtasks:
                sub.completed = True
            was_not_completed = c_item.status != Status.COMPLETED
            if was_not_completed:
                c_item.status = Status.COMPLETED
                c_item.completed_at = now
                if c_item.recurrence is not None:
                    spawned = _spawn_recurring_occurrence(
                        c_item, next_id, now, reference_date=reference_date
                    )
                    items.append(spawned)
                    next_id += 1
            c_item.updated_at = now

        self.storage.save(items, next_id)
        return target

    def reopen_todo(self, todo_id: int) -> TodoItem:
        """Reopen a todo item back to pending status."""
        return self.update_todo(todo_id, status=Status.PENDING)

    @_with_storage_lock
    def add_subtask(self, todo_id: int, title: str) -> Subtask:
        """Add an embedded subtask to an existing TodoItem."""
        items, next_id = self.storage.load()
        for item in items:
            if item.id == todo_id:
                next_sub_id = max((s.id for s in item.subtasks), default=0) + 1
                subtask = Subtask(id=next_sub_id, title=title, completed=False)
                item.subtasks.append(subtask)
                item.updated_at = utc_now_iso()
                self.storage.save(items, next_id)
                return subtask
        raise TodoNotFoundError(f"Todo #{todo_id} not found.")

    @_with_storage_lock
    def update_subtask(
        self,
        todo_id: int,
        subtask_id: int,
        title: str | None = None,
        completed: bool | None = None,
    ) -> Subtask:
        """Update the title and/or completion state of an embedded subtask."""
        items, next_id = self.storage.load()
        for item in items:
            if item.id == todo_id:
                for sub in item.subtasks:
                    if sub.id == subtask_id:
                        if title is not None:
                            sub.title = validate_title(title)
                        if completed is not None:
                            if not isinstance(completed, bool):
                                raise TodoValidationError(
                                    "Subtask completed must be a boolean."
                                )
                            sub.completed = completed
                        item.updated_at = utc_now_iso()
                        self.storage.save(items, next_id)
                        return sub
                raise TodoNotFoundError(
                    f"Subtask #{subtask_id} not found in todo #{todo_id}."
                )
        raise TodoNotFoundError(f"Todo #{todo_id} not found.")

    def complete_subtask(self, todo_id: int, subtask_id: int) -> Subtask:
        """Mark an embedded subtask as completed."""
        return self.update_subtask(todo_id, subtask_id, completed=True)

    def reopen_subtask(self, todo_id: int, subtask_id: int) -> Subtask:
        """Mark an embedded subtask as not completed."""
        return self.update_subtask(todo_id, subtask_id, completed=False)

    @_with_storage_lock
    def remove_subtask(self, todo_id: int, subtask_id: int) -> Subtask:
        """Remove an embedded subtask from a TodoItem and return it."""
        items, next_id = self.storage.load()
        for item in items:
            if item.id == todo_id:
                for idx, sub in enumerate(item.subtasks):
                    if sub.id == subtask_id:
                        removed = item.subtasks.pop(idx)
                        item.updated_at = utc_now_iso()
                        self.storage.save(items, next_id)
                        return removed
                raise TodoNotFoundError(
                    f"Subtask #{subtask_id} not found in todo #{todo_id}."
                )
        raise TodoNotFoundError(f"Todo #{todo_id} not found.")

    delete_subtask = remove_subtask

    @_with_storage_lock
    def delete_todo(self, todo_id: int, cascade: bool = False) -> TodoItem:
        """Delete a todo item by ID and return the deleted item.

        If cascade is True, all descendant child TodoItems are also deleted.
        Otherwise, direct children have their parent_id cleared to None.
        """
        items, next_id = self.storage.load()
        target: TodoItem | None = None
        for item in items:
            if item.id == todo_id:
                target = item
                break
        if target is None:
            raise TodoNotFoundError(f"Todo #{todo_id} not found.")

        if cascade:
            to_delete: set[int] = {todo_id}
            changed = True
            while changed:
                changed = False
                for item in items:
                    if item.parent_id in to_delete and item.id not in to_delete:
                        to_delete.add(item.id)
                        changed = True
            remaining = [item for item in items if item.id not in to_delete]
        else:
            remaining = []
            for item in items:
                if item.id == todo_id:
                    continue
                if item.parent_id == todo_id:
                    item.parent_id = None
                remaining.append(item)

        self.storage.save(remaining, next_id)
        return target

    @_with_storage_lock
    def clear_completed(self) -> int:
        """Remove all completed todo items and return the number removed."""
        items, next_id = self.storage.load()
        remaining = [item for item in items if item.status != Status.COMPLETED]
        removed_count = len(items) - len(remaining)
        if removed_count > 0:
            remaining_ids = {item.id for item in remaining}
            for item in remaining:
                if item.parent_id is not None and item.parent_id not in remaining_ids:
                    item.parent_id = None
            self.storage.save(remaining, next_id)
        return removed_count

    @_with_storage_lock
    def get_stats(self, reference_date: date | None = None) -> dict[str, Any]:
        """Compute summary statistics across all todo items."""
        items, _ = self.storage.load()
        total = len(items)
        pending = sum(1 for item in items if item.status == Status.PENDING)
        in_progress = sum(1 for item in items if item.status == Status.IN_PROGRESS)
        completed = sum(1 for item in items if item.status == Status.COMPLETED)
        overdue = sum(1 for item in items if item.is_overdue(reference_date))
        recurring = sum(1 for item in items if item.recurrence is not None)
        subtasks_total = sum(len(item.subtasks) for item in items)
        subtasks_completed = sum(
            sum(1 for s in item.subtasks if s.completed) for item in items
        )

        by_priority = {
            p.value: sum(1 for item in items if item.priority == p) for p in Priority
        }
        tag_counts: dict[str, int] = {}
        for item in items:
            for tag in item.tags:
                tag_counts[tag] = tag_counts.get(tag, 0) + 1

        completion_rate = round((completed / total) * 100, 1) if total > 0 else 0.0
        return {
            "total": total,
            "pending": pending,
            "in_progress": in_progress,
            "completed": completed,
            "overdue": overdue,
            "recurring": recurring,
            "subtasks_total": subtasks_total,
            "subtasks_completed": subtasks_completed,
            "completion_rate": completion_rate,
            "by_priority": by_priority,
            "by_tag": dict(sorted(tag_counts.items())),
        }

    @_with_storage_lock
    def export_todos(self, filepath: str | Path, fmt: str = "json") -> int:
        """Export todos to a JSON or CSV file. Returns number of exported items."""
        fmt_normalized = fmt.strip().lower()
        if fmt_normalized not in ("json", "csv"):
            raise TodoValidationError(
                f"Invalid export format '{fmt}'. Must be 'json' or 'csv'."
            )

        items, _ = self.storage.load()
        target = Path(filepath).expanduser().resolve()

        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            if fmt_normalized == "json":
                data = [item.to_dict() for item in items]
                target.write_text(
                    json.dumps(data, indent=2, ensure_ascii=False) + "\n",
                    encoding="utf-8",
                )
            else:
                fieldnames = [
                    "id",
                    "title",
                    "description",
                    "priority",
                    "status",
                    "tags",
                    "due_date",
                    "recurrence",
                    "parent_id",
                    "subtasks",
                    "created_at",
                    "updated_at",
                    "completed_at",
                ]
                with target.open("w", encoding="utf-8", newline="") as f:
                    writer = csv.DictWriter(f, fieldnames=fieldnames)
                    writer.writeheader()
                    for item in items:
                        row = item.to_dict()
                        row["tags"] = ",".join(item.tags)
                        row["due_date"] = item.due_date or ""
                        row["recurrence"] = (
                            item.recurrence.value if item.recurrence else ""
                        )
                        row["parent_id"] = (
                            str(item.parent_id) if item.parent_id is not None else ""
                        )
                        row["subtasks"] = json.dumps(
                            [s.to_dict() for s in item.subtasks], ensure_ascii=False
                        )
                        row["completed_at"] = item.completed_at or ""
                        writer.writerow(row)
        except OSError as exc:
            raise StorageError(f"Failed to export todos to '{target}': {exc}") from exc

        return len(items)

    @_with_storage_lock
    def import_todos(self, filepath: str | Path) -> int:
        """Import todos from a JSON list or storage object file, assigning fresh IDs."""
        source = Path(filepath).expanduser().resolve()
        if not source.exists():
            raise StorageError(f"Import file '{source}' does not exist.")

        try:
            raw_text = source.read_text(encoding="utf-8")
        except OSError as exc:
            raise StorageError(f"Failed to read import file '{source}': {exc}") from exc

        try:
            parsed = json.loads(raw_text)
        except json.JSONDecodeError as exc:
            raise StorageError(f"Invalid JSON in import file '{source}': {exc}") from exc

        if isinstance(parsed, dict) and "todos" in parsed:
            raw_items = parsed["todos"]
        elif isinstance(parsed, list):
            raw_items = parsed
        else:
            raise StorageError(
                "Import JSON must be a list of todo objects or a storage object containing 'todos'."
            )

        if not isinstance(raw_items, list):
            raise StorageError("Import 'todos' field must be a list.")

        items, next_id = self.storage.load()
        existing_ids = {item.id for item in items}
        id_map: dict[int, int] = {}
        imported_items: list[ tuple[TodoItem, int | None] ] = []
        now = utc_now_iso()

        for entry in raw_items:
            if not isinstance(entry, dict) or "title" not in entry:
                raise TodoValidationError(
                    "Each imported todo entry must be a JSON object with a 'title' field."
                )
            old_id = entry.get("id")
            raw_parent = entry.get("parent_id")
            entry_copy = dict(entry)
            entry_copy["id"] = next_id
            entry_copy["parent_id"] = None
            entry_copy.setdefault("created_at", now)
            entry_copy.setdefault("updated_at", now)
            new_item = TodoItem.from_dict(entry_copy)
            if isinstance(old_id, int) and not isinstance(old_id, bool):
                id_map[old_id] = next_id
            imported_items.append(
                (
                    new_item,
                    raw_parent
                    if isinstance(raw_parent, int) and not isinstance(raw_parent, bool)
                    else None,
                )
            )
            next_id += 1

        for new_item, raw_parent in imported_items:
            if raw_parent is not None:
                if raw_parent in id_map and id_map[raw_parent] != new_item.id:
                    new_item.parent_id = id_map[raw_parent]
                elif raw_parent in existing_ids:
                    new_item.parent_id = raw_parent
            items.append(new_item)

        _assert_no_parent_cycles(items)

        imported_count = len(imported_items)
        if imported_count > 0:
            self.storage.save(items, next_id)

        return imported_count
