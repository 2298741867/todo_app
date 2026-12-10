"""Unit tests for todo_app.models."""

from __future__ import annotations

import unittest
from datetime import date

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


class TestPriority(unittest.TestCase):
    """Tests for Priority enum."""

    def test_from_str_valid(self) -> None:
        self.assertEqual(Priority.from_str("low"), Priority.LOW)
        self.assertEqual(Priority.from_str("  MEDIUM "), Priority.MEDIUM)
        self.assertEqual(Priority.from_str("HIGH"), Priority.HIGH)
        self.assertEqual(Priority.from_str(Priority.HIGH), Priority.HIGH)

    def test_from_str_invalid_type(self) -> None:
        with self.assertRaises(TodoValidationError):
            Priority.from_str(123)  # type: ignore[arg-type]

    def test_from_str_invalid_value(self) -> None:
        with self.assertRaises(TodoValidationError):
            Priority.from_str("urgent")

    def test_weights(self) -> None:
        self.assertLess(Priority.LOW.weight, Priority.MEDIUM.weight)
        self.assertLess(Priority.MEDIUM.weight, Priority.HIGH.weight)


class TestStatus(unittest.TestCase):
    """Tests for Status enum."""

    def test_from_str_valid(self) -> None:
        self.assertEqual(Status.from_str("pending"), Status.PENDING)
        self.assertEqual(Status.from_str("in-progress"), Status.IN_PROGRESS)
        self.assertEqual(Status.from_str(" IN_PROGRESS "), Status.IN_PROGRESS)
        self.assertEqual(Status.from_str("completed"), Status.COMPLETED)
        self.assertEqual(Status.from_str(Status.COMPLETED), Status.COMPLETED)

    def test_from_str_invalid_type(self) -> None:
        with self.assertRaises(TodoValidationError):
            Status.from_str(None)  # type: ignore[arg-type]

    def test_from_str_invalid_value(self) -> None:
        with self.assertRaises(TodoValidationError):
            Status.from_str("archived")


class TestRecurrence(unittest.TestCase):
    """Tests for Recurrence enum and recurrence helpers."""

    def test_from_str_valid(self) -> None:
        self.assertEqual(Recurrence.from_str("daily"), Recurrence.DAILY)
        self.assertEqual(Recurrence.from_str(" WEEKLY "), Recurrence.WEEKLY)
        self.assertEqual(Recurrence.from_str("monthly"), Recurrence.MONTHLY)
        self.assertEqual(Recurrence.from_str("YEARLY"), Recurrence.YEARLY)
        self.assertEqual(Recurrence.from_str(Recurrence.DAILY), Recurrence.DAILY)

    def test_from_str_invalid_type(self) -> None:
        with self.assertRaises(TodoValidationError):
            Recurrence.from_str(123)  # type: ignore[arg-type]

    def test_from_str_invalid_value(self) -> None:
        with self.assertRaises(TodoValidationError):
            Recurrence.from_str("biweekly")

    def test_validate_recurrence(self) -> None:
        self.assertIsNone(validate_recurrence(None))
        self.assertIsNone(validate_recurrence(""))
        self.assertIsNone(validate_recurrence("  none "))
        self.assertEqual(validate_recurrence(Recurrence.WEEKLY), Recurrence.WEEKLY)
        self.assertEqual(validate_recurrence("monthly"), Recurrence.MONTHLY)
        with self.assertRaises(TodoValidationError):
            validate_recurrence(99)  # type: ignore[arg-type]

    def test_advance_due_date(self) -> None:
        # Daily & Weekly from string due_date
        self.assertEqual(advance_due_date("2026-03-10", "daily"), "2026-03-11")
        self.assertEqual(advance_due_date("2026-03-10", Recurrence.WEEKLY), "2026-03-17")

        # Monthly end-of-month clamping (non-leap and leap year) and December rollover
        self.assertEqual(advance_due_date("2026-01-31", "monthly"), "2026-02-28")
        self.assertEqual(advance_due_date("2024-01-31", "monthly"), "2024-02-29")
        self.assertEqual(advance_due_date("2026-12-15", "monthly"), "2027-01-15")

        # Yearly including leap-day clamping
        self.assertEqual(advance_due_date("2024-02-29", "yearly"), "2025-02-28")
        self.assertEqual(advance_due_date("2026-06-15", "yearly"), "2027-06-15")

        # Passing date object, None, or blank string with reference_date
        ref = date(2026, 5, 1)
        self.assertEqual(advance_due_date(ref, "daily"), "2026-05-02")
        self.assertEqual(advance_due_date(None, "daily", reference_date=ref), "2026-05-02")
        self.assertEqual(advance_due_date("   ", "daily", reference_date=ref), "2026-05-02")


class TestValidators(unittest.TestCase):
    """Tests for field validation helpers."""

    def test_utc_now_iso(self) -> None:
        ts = utc_now_iso()
        self.assertTrue(ts.endswith("+00:00") or ts.endswith("Z"))

    def test_validate_title(self) -> None:
        self.assertEqual(validate_title("  Buy milk  "), "Buy milk")
        with self.assertRaises(TodoValidationError):
            validate_title(123)  # type: ignore[arg-type]
        with self.assertRaises(TodoValidationError):
            validate_title("   ")
        with self.assertRaises(TodoValidationError):
            validate_title("a" * 201)

    def test_validate_due_date(self) -> None:
        self.assertIsNone(validate_due_date(None))
        self.assertIsNone(validate_due_date("   "))
        self.assertEqual(validate_due_date(" 2026-12-31 "), "2026-12-31")

        # Natural-language keywords, offsets, and weekdays with a fixed reference_date
        # 2026-11-16 is a Monday (weekday == 0)
        ref = date(2026, 11, 16)
        self.assertEqual(validate_due_date("today", reference_date=ref), "2026-11-16")
        self.assertEqual(validate_due_date("TOMORROW", reference_date=ref), "2026-11-17")
        self.assertEqual(validate_due_date("tmr", reference_date=ref), "2026-11-17")
        self.assertEqual(validate_due_date("yesterday", reference_date=ref), "2026-11-15")

        # Compact offsets (+Nd, -Nd, +Nw, +Nm, +Ny)
        self.assertEqual(validate_due_date("+3d", reference_date=ref), "2026-11-19")
        self.assertEqual(validate_due_date("-2d", reference_date=ref), "2026-11-14")
        self.assertEqual(validate_due_date("+2w", reference_date=ref), "2026-11-30")
        self.assertEqual(
            validate_due_date("+1m", reference_date=date(2026, 1, 31)), "2026-02-28"
        )
        self.assertEqual(
            validate_due_date("+1y", reference_date=date(2024, 2, 29)), "2025-02-28"
        )

        # Phrase offsets ("in N days/weeks/months/years")
        self.assertEqual(validate_due_date("in 5 days", reference_date=ref), "2026-11-21")
        self.assertEqual(validate_due_date("in 1 week", reference_date=ref), "2026-11-23")
        self.assertEqual(validate_due_date("in 2 months", reference_date=ref), "2027-01-16")
        self.assertEqual(validate_due_date("in 1 year", reference_date=ref), "2027-11-16")

        # Weekday resolution when ref is Monday (2026-11-16):
        # 'monday' and 'next monday' resolve to 7 days out (2026-11-23)
        # 'this monday' resolves to 0 days out (2026-11-16)
        # 'friday' / 'next fri' / 'this friday' all resolve to 4 days out (2026-11-20)
        self.assertEqual(validate_due_date("monday", reference_date=ref), "2026-11-23")
        self.assertEqual(validate_due_date("next monday", reference_date=ref), "2026-11-23")
        self.assertEqual(validate_due_date("this monday", reference_date=ref), "2026-11-16")
        self.assertEqual(validate_due_date("friday", reference_date=ref), "2026-11-20")
        self.assertEqual(validate_due_date("next fri", reference_date=ref), "2026-11-20")
        self.assertEqual(validate_due_date("this friday", reference_date=ref), "2026-11-20")

        with self.assertRaises(TodoValidationError):
            validate_due_date(20261231)  # type: ignore[arg-type]
        with self.assertRaises(TodoValidationError):
            validate_due_date("31-12-2026")
        with self.assertRaises(TodoValidationError):
            validate_due_date("2026-02-30")
        with self.assertRaises(TodoValidationError):
            validate_due_date("next funday", reference_date=ref)
        with self.assertRaises(TodoValidationError):
            validate_due_date("this funday", reference_date=ref)

    def test_normalize_tags(self) -> None:
        self.assertEqual(normalize_tags(None), [])
        self.assertEqual(normalize_tags(""), [])
        self.assertEqual(normalize_tags(" work, urgent , WORK, "), ["work", "urgent"])
        self.assertEqual(
            normalize_tags(["Home", "chore, errand", "home"]),
            ["home", "chore", "errand"],
        )
        with self.assertRaises(TodoValidationError):
            normalize_tags([123])  # type: ignore[list-item]
        with self.assertRaises(TodoValidationError):
            normalize_tags(42)  # type: ignore[arg-type]


class TestSubtask(unittest.TestCase):
    """Tests for Subtask dataclass and normalize_subtasks."""

    def test_subtask_creation_and_serialization(self) -> None:
        sub = Subtask(id=1, title="  Step 1 ")
        self.assertEqual(sub.id, 1)
        self.assertEqual(sub.title, "Step 1")
        self.assertFalse(sub.completed)
        d = sub.to_dict()
        self.assertEqual(d, {"id": 1, "title": "Step 1", "completed": False})
        self.assertEqual(Subtask.from_dict(d), sub)

    def test_subtask_validation_errors(self) -> None:
        with self.assertRaises(TodoValidationError):
            Subtask(id=0, title="Bad id")
        with self.assertRaises(TodoValidationError):
            Subtask(id=True, title="Bool id")  # type: ignore[arg-type]
        with self.assertRaises(TodoValidationError):
            Subtask(id=1, title="Bad completed", completed="yes")  # type: ignore[arg-type]
        with self.assertRaises(TodoValidationError):
            Subtask.from_dict("not a dict")  # type: ignore[arg-type]
        with self.assertRaises(TodoValidationError):
            Subtask.from_dict({"id": 1})

    def test_normalize_subtasks(self) -> None:
        self.assertEqual(normalize_subtasks(None), [])
        items = normalize_subtasks(
            [
                Subtask(id=2, title="Second", completed=True),
                "First auto",
                {"id": 3, "title": "Third", "completed": False},
                "Fourth auto",
            ]
        )
        self.assertEqual([s.id for s in items], [2, 1, 3, 4])
        self.assertEqual(items[1].title, "First auto")
        self.assertEqual(items[3].id, 4)

        with self.assertRaises(TodoValidationError):
            normalize_subtasks("not a list")  # type: ignore[arg-type]
        with self.assertRaises(TodoValidationError):
            normalize_subtasks([123])  # type: ignore[list-item]
        with self.assertRaises(TodoValidationError):
            normalize_subtasks([Subtask(id=1, title="A"), Subtask(id=1, title="B")])


class TestTodoItem(unittest.TestCase):
    """Tests for TodoItem dataclass."""

    def test_creation_and_defaults(self) -> None:
        item = TodoItem(id=1, title="Write tests")
        self.assertEqual(item.id, 1)
        self.assertEqual(item.title, "Write tests")
        self.assertEqual(item.description, "")
        self.assertEqual(item.priority, Priority.MEDIUM)
        self.assertEqual(item.status, Status.PENDING)
        self.assertEqual(item.tags, [])
        self.assertIsNone(item.due_date)
        self.assertIsNone(item.recurrence)
        self.assertIsNone(item.parent_id)
        self.assertEqual(item.subtasks, [])
        self.assertIsNone(item.completed_at)
        self.assertEqual(item.subtask_progress(), (0, 0))

    def test_completed_status_sets_completed_at(self) -> None:
        item = TodoItem(id=1, title="Done task", status=Status.COMPLETED)
        self.assertEqual(item.completed_at, item.updated_at)

        # Non-completed status clears completed_at if passed
        item2 = TodoItem(
            id=2,
            title="Pending task",
            status=Status.PENDING,
            completed_at="2026-01-01T00:00:00+00:00",
        )
        self.assertIsNone(item2.completed_at)

    def test_invalid_id_parent_or_description(self) -> None:
        with self.assertRaises(TodoValidationError):
            TodoItem(id=0, title="Bad id")
        with self.assertRaises(TodoValidationError):
            TodoItem(id=True, title="Bool id")  # type: ignore[arg-type]
        with self.assertRaises(TodoValidationError):
            TodoItem(id="1", title="Str id")  # type: ignore[arg-type]
        with self.assertRaises(TodoValidationError):
            TodoItem(id=1, title="Valid", description=123)  # type: ignore[arg-type]
        with self.assertRaises(TodoValidationError):
            TodoItem(id=1, title="Valid", parent_id=0)
        with self.assertRaises(TodoValidationError):
            TodoItem(id=1, title="Valid", parent_id=True)  # type: ignore[arg-type]
        with self.assertRaises(TodoValidationError):
            TodoItem(id=1, title="Self parent", parent_id=1)

    def test_is_overdue(self) -> None:
        ref = date(2026, 6, 15)
        no_due = TodoItem(id=1, title="No due")
        self.assertFalse(no_due.is_overdue(ref))

        past_due = TodoItem(id=2, title="Past", due_date="2026-06-14")
        self.assertTrue(past_due.is_overdue(ref))

        today_due = TodoItem(id=3, title="Today", due_date="2026-06-15")
        self.assertFalse(today_due.is_overdue(ref))

        completed_past = TodoItem(
            id=4, title="Done", due_date="2026-01-01", status=Status.COMPLETED
        )
        self.assertFalse(completed_past.is_overdue(ref))

        # Default reference_date (date.today())
        far_past = TodoItem(id=5, title="Far past", due_date="2000-01-01")
        self.assertTrue(far_past.is_overdue())

    def test_to_dict_and_from_dict(self) -> None:
        original = TodoItem(
            id=7,
            title="Deploy service",
            description="Production release",
            priority=Priority.HIGH,
            status=Status.IN_PROGRESS,
            tags=["devops", "prod"],
            due_date="2026-12-01",
            recurrence=Recurrence.WEEKLY,
            parent_id=2,
            subtasks=[
                Subtask(id=1, title="Run migrations", completed=True),
                Subtask(id=2, title="Smoke test", completed=False),
            ],
        )
        self.assertEqual(original.subtask_progress(), (1, 2))
        data = original.to_dict()
        restored = TodoItem.from_dict(data)
        self.assertEqual(restored, original)

    def test_from_dict_errors(self) -> None:
        with self.assertRaises(TodoValidationError):
            TodoItem.from_dict("not a dict")  # type: ignore[arg-type]
        with self.assertRaises(TodoValidationError):
            TodoItem.from_dict({"id": 1})
