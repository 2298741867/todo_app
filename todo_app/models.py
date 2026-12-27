"""Data models and validation for the CLI Todo application."""

from __future__ import annotations

import calendar
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from enum import Enum
from typing import Any

WEEKDAY_MAP: dict[str, int] = {
    "monday": 0,
    "mon": 0,
    "tuesday": 1,
    "tue": 1,
    "tues": 1,
    "wednesday": 2,
    "wed": 2,
    "thursday": 3,
    "thu": 3,
    "thur": 3,
    "thurs": 3,
    "friday": 4,
    "fri": 4,
    "saturday": 5,
    "sat": 5,
    "sunday": 6,
    "sun": 6,
}

_COMPACT_OFFSET_RE = re.compile(r"^([+-]?\d+)\s*([dwmy])$")
_IN_OFFSET_RE = re.compile(
    r"^in\s+(\d+)\s+(day|days|week|weeks|month|months|year|years)$"
)


class TodoValidationError(ValueError):
    """Raised when a todo item or field fails validation."""


class Priority(str, Enum):
    """Priority level of a todo item."""

    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"

    @classmethod
    def from_str(cls, value: str | Priority) -> Priority:
        """Parse a Priority from a string or Priority instance."""
        if isinstance(value, cls):
            return value
        if not isinstance(value, str):
            raise TodoValidationError(f"Invalid priority type: {type(value).__name__}")
        normalized = value.strip().lower()
        for member in cls:
            if member.value == normalized:
                return member
        valid = ", ".join(m.value for m in cls)
        raise TodoValidationError(f"Invalid priority '{value}'. Must be one of: {valid}")

    @property
    def weight(self) -> int:
        """Numeric weight for sorting (higher value = higher priority)."""
        weights = {
            Priority.LOW: 1,
            Priority.MEDIUM: 2,
            Priority.HIGH: 3,
        }
        return weights[self]


class Status(str, Enum):
    """Lifecycle status of a todo item."""

    PENDING = "pending"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"

    @classmethod
    def from_str(cls, value: str | Status) -> Status:
        """Parse a Status from a string or Status instance."""
        if isinstance(value, cls):
            return value
        if not isinstance(value, str):
            raise TodoValidationError(f"Invalid status type: {type(value).__name__}")
        normalized = value.strip().lower().replace("-", "_")
        for member in cls:
            if member.value == normalized:
                return member
        valid = ", ".join(m.value for m in cls)
        raise TodoValidationError(f"Invalid status '{value}'. Must be one of: {valid}")


class Recurrence(str, Enum):
    """Recurrence interval for a repeating todo item."""

    DAILY = "daily"
    WEEKLY = "weekly"
    MONTHLY = "monthly"
    YEARLY = "yearly"

    @classmethod
    def from_str(cls, value: str | Recurrence) -> Recurrence:
        """Parse a Recurrence from a string or Recurrence instance."""
        if isinstance(value, cls):
            return value
        if not isinstance(value, str):
            raise TodoValidationError(f"Invalid recurrence type: {type(value).__name__}")
        normalized = value.strip().lower()
        for member in cls:
            if member.value == normalized:
                return member
        valid = ", ".join(m.value for m in cls)
        raise TodoValidationError(
            f"Invalid recurrence '{value}'. Must be one of: {valid}"
        )


def utc_now_iso() -> str:
    """Return the current UTC timestamp in ISO 8601 format."""
    return datetime.now(UTC).replace(microsecond=0).isoformat()


def validate_title(title: str) -> str:
    """Validate and normalize a todo or subtask title."""
    if not isinstance(title, str):
        raise TodoValidationError("Title must be a string.")
    cleaned = title.strip()
    if not cleaned:
        raise TodoValidationError("Title cannot be empty.")
    if len(cleaned) > 200:
        raise TodoValidationError("Title cannot exceed 200 characters.")
    return cleaned


def _add_months(base: date, months: int) -> date:
    """Add a signed number of calendar months to base, clamping day to month length."""
    total_months = (base.year * 12 + (base.month - 1)) + months
    year, month_zero = divmod(total_months, 12)
    month = month_zero + 1
    max_day = calendar.monthrange(year, month)[1]
    return date(year, month, min(base.day, max_day))


def _add_years(base: date, years: int) -> date:
    """Add a signed number of calendar years to base, clamping Feb 29 when needed."""
    year = base.year + years
    max_day = calendar.monthrange(year, base.month)[1]
    return date(year, base.month, min(base.day, max_day))


def _apply_offset(base: date, amount: int, unit: str) -> str:
    """Apply a relative offset in days/weeks/months/years to base and return ISO string."""
    if unit.startswith("d"):
        return (base + timedelta(days=amount)).isoformat()
    if unit.startswith("w"):
        return (base + timedelta(days=7 * amount)).isoformat()
    if unit.startswith("m"):
        return _add_months(base, amount).isoformat()
    return _add_years(base, amount).isoformat()


def validate_due_date(
    due_date: str | None, reference_date: date | None = None
) -> str | None:
    """Validate and normalize a due date string into YYYY-MM-DD format.

    Supports:
    - None or empty/whitespace string -> None
    - ISO format: YYYY-MM-DD
    - Keywords: 'today', 'tomorrow' ('tmr'), 'yesterday'
    - Compact offsets: '+3d', '-1d', '+2w', '+1m', '+1y' (or without '+')
    - Phrase offsets: 'in 3 days', 'in 2 weeks', 'in 1 month', 'in 1 year'
    - Weekdays: '<weekday>' or 'next <weekday>' (1..7 days ahead),
      'this <weekday>' (0..6 days ahead)
    """
    if due_date is None:
        return None
    if not isinstance(due_date, str):
        raise TodoValidationError("Due date must be a string in YYYY-MM-DD or natural format.")
    cleaned = due_date.strip()
    if not cleaned:
        return None

    lowered = " ".join(cleaned.lower().split())
    base = reference_date or date.today()

    if lowered == "today":
        return base.isoformat()
    if lowered in ("tomorrow", "tmr"):
        return (base + timedelta(days=1)).isoformat()
    if lowered == "yesterday":
        return (base - timedelta(days=1)).isoformat()

    compact_match = _COMPACT_OFFSET_RE.match(lowered)
    if compact_match:
        amount = int(compact_match.group(1))
        unit = compact_match.group(2)
        return _apply_offset(base, amount, unit)

    in_match = _IN_OFFSET_RE.match(lowered)
    if in_match:
        amount = int(in_match.group(1))
        unit = in_match.group(2)
        return _apply_offset(base, amount, unit)

    if lowered in WEEKDAY_MAP:
        target_wd = WEEKDAY_MAP[lowered]
        days_ahead = (target_wd - base.weekday()) % 7 or 7
        return (base + timedelta(days=days_ahead)).isoformat()

    if lowered.startswith("next "):
        wd_token = lowered[5:]
        if wd_token in WEEKDAY_MAP:
            target_wd = WEEKDAY_MAP[wd_token]
            days_ahead = (target_wd - base.weekday()) % 7 or 7
            return (base + timedelta(days=days_ahead)).isoformat()

    if lowered.startswith("this "):
        wd_token = lowered[5:]
        if wd_token in WEEKDAY_MAP:
            target_wd = WEEKDAY_MAP[wd_token]
            days_ahead = (target_wd - base.weekday()) % 7
            return (base + timedelta(days=days_ahead)).isoformat()

    try:
        parsed = date.fromisoformat(cleaned)
    except ValueError as exc:
        raise TodoValidationError(
            f"Invalid due date '{due_date}'. Expected YYYY-MM-DD or natural date (e.g. today, tomorrow, +3d, next monday)."
        ) from exc
    return parsed.isoformat()


parse_due_date = validate_due_date


def validate_recurrence(recurrence: str | Recurrence | None) -> Recurrence | None:
    """Validate and normalize an optional recurrence setting."""
    if recurrence is None:
        return None
    if isinstance(recurrence, Recurrence):
        return recurrence
    if not isinstance(recurrence, str):
        raise TodoValidationError(
            f"Invalid recurrence type: {type(recurrence).__name__}"
        )
    cleaned = recurrence.strip().lower()
    if not cleaned or cleaned == "none":
        return None
    return Recurrence.from_str(cleaned)


def advance_due_date(
    due_date: str | date | None,
    recurrence: str | Recurrence,
    reference_date: date | None = None,
) -> str:
    """Calculate the next due date (YYYY-MM-DD) for a given recurrence interval."""
    rec = Recurrence.from_str(recurrence)
    if isinstance(due_date, date):
        base = due_date
    elif due_date is not None:
        validated = validate_due_date(due_date, reference_date=reference_date)
        base = (
            date.fromisoformat(validated)
            if validated is not None
            else (reference_date or date.today())
        )
    else:
        base = reference_date or date.today()

    if rec == Recurrence.DAILY:
        return (base + timedelta(days=1)).isoformat()
    if rec == Recurrence.WEEKLY:
        return (base + timedelta(days=7)).isoformat()
    if rec == Recurrence.MONTHLY:
        return _add_months(base, 1).isoformat()
    # Recurrence.YEARLY
    return _add_years(base, 1).isoformat()


def normalize_tags(tags: list[str] | tuple[str, ...] | str | None) -> list[str]:
    """Normalize a collection or comma-separated string of tags into unique lowercase strings."""
    if tags is None:
        return []
    if isinstance(tags, str):
        raw_items = tags.split(",")
    elif isinstance(tags, (list, tuple)):
        raw_items = []
        for item in tags:
            if not isinstance(item, str):
                raise TodoValidationError("Each tag must be a string.")
            raw_items.extend(item.split(","))
    else:
        raise TodoValidationError("Tags must be a list of strings or a comma-separated string.")

    result: list[str] = []
    seen: set[str] = set()
    for raw in raw_items:
        tag = raw.strip().lower()
        if tag and tag not in seen:
            seen.add(tag)
            result.append(tag)
    return result


@dataclass
class Subtask:
    """Represents a checklist subtask within a TodoItem."""

    id: int
    title: str
    completed: bool = False

    def __post_init__(self) -> None:
        if not isinstance(self.id, int) or isinstance(self.id, bool) or self.id < 1:
            raise TodoValidationError("Subtask id must be a positive integer.")
        self.title = validate_title(self.title)
        if not isinstance(self.completed, bool):
            raise TodoValidationError("Subtask completed must be a boolean.")

    def to_dict(self) -> dict[str, Any]:
        """Serialize the Subtask to a JSON-compatible dictionary."""
        return {
            "id": self.id,
            "title": self.title,
            "completed": self.completed,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Subtask:
        """Deserialize a Subtask from a dictionary."""
        if not isinstance(data, dict):
            raise TodoValidationError("Subtask data must be a dictionary.")
        if "id" not in data or "title" not in data:
            raise TodoValidationError("Subtask dictionary must contain 'id' and 'title'.")
        return cls(
            id=data["id"],
            title=data["title"],
            completed=data.get("completed", False),
        )


def normalize_subtasks(
    subtasks: Sequence[Subtask | dict[str, Any] | str] | None,
) -> list[Subtask]:
    """Normalize a list of Subtask instances, dicts, or title strings into validated Subtasks."""
    if subtasks is None:
        return []
    if not isinstance(subtasks, list):
        raise TodoValidationError("Subtasks must be a list.")

    result: list[Subtask] = []
    seen_ids: set[int] = set()
    next_auto_id = 1

    for entry in subtasks:
        if isinstance(entry, Subtask):
            item = entry
        elif isinstance(entry, dict):
            item = Subtask.from_dict(entry)
        elif isinstance(entry, str):
            while next_auto_id in seen_ids:
                next_auto_id += 1
            item = Subtask(id=next_auto_id, title=entry, completed=False)
        else:
            raise TodoValidationError(
                "Each subtask must be a Subtask, dictionary, or title string."
            )
        if item.id in seen_ids:
            raise TodoValidationError(f"Duplicate subtask id {item.id}.")
        seen_ids.add(item.id)
        result.append(item)

    return result


@dataclass
class TodoItem:
    """Represents a single Todo item."""

    id: int
    title: str
    description: str = ""
    priority: Priority = Priority.MEDIUM
    status: Status = Status.PENDING
    tags: list[str] = field(default_factory=list)
    due_date: str | None = None
    recurrence: Recurrence | None = None
    parent_id: int | None = None
    subtasks: list[Subtask] = field(default_factory=list)
    created_at: str = field(default_factory=utc_now_iso)
    updated_at: str = field(default_factory=utc_now_iso)
    completed_at: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.id, int) or isinstance(self.id, bool) or self.id < 1:
            raise TodoValidationError("Todo id must be a positive integer.")
        self.title = validate_title(self.title)
        if not isinstance(self.description, str):
            raise TodoValidationError("Description must be a string.")
        self.description = self.description.strip()
        self.priority = Priority.from_str(self.priority)
        self.status = Status.from_str(self.status)
        self.tags = normalize_tags(self.tags)
        self.due_date = validate_due_date(self.due_date)
        self.recurrence = validate_recurrence(self.recurrence)
        if self.parent_id is not None:
            if (
                not isinstance(self.parent_id, int)
                or isinstance(self.parent_id, bool)
                or self.parent_id < 1
            ):
                raise TodoValidationError("Parent id must be a positive integer.")
            if self.parent_id == self.id:
                raise TodoValidationError("A todo item cannot be its own parent.")
        self.subtasks = normalize_subtasks(self.subtasks)
        if self.status == Status.COMPLETED and self.completed_at is None:
            self.completed_at = self.updated_at
        elif self.status != Status.COMPLETED:
            self.completed_at = None

    def is_overdue(self, reference_date: date | None = None) -> bool:
        """Return True if the item is not completed and its due_date is strictly before reference_date."""
        if self.status == Status.COMPLETED or not self.due_date:
            return False
        today = reference_date or date.today()
        return date.fromisoformat(self.due_date) < today

    def subtask_progress(self) -> tuple[int, int]:
        """Return (completed_count, total_count) for embedded subtasks."""
        total = len(self.subtasks)
        done = sum(1 for s in self.subtasks if s.completed)
        return done, total

    def to_dict(self) -> dict[str, Any]:
        """Serialize the TodoItem to a JSON-compatible dictionary."""
        return {
            "id": self.id,
            "title": self.title,
            "description": self.description,
            "priority": self.priority.value,
            "status": self.status.value,
            "tags": list(self.tags),
            "due_date": self.due_date,
            "recurrence": self.recurrence.value if self.recurrence else None,
            "parent_id": self.parent_id,
            "subtasks": [s.to_dict() for s in self.subtasks],
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "completed_at": self.completed_at,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> TodoItem:
        """Deserialize a TodoItem from a dictionary."""
        if not isinstance(data, dict):
            raise TodoValidationError("Todo item data must be a dictionary.")
        if "id" not in data or "title" not in data:
            raise TodoValidationError("Todo item dictionary must contain 'id' and 'title'.")
        created = data.get("created_at") or utc_now_iso()
        updated = data.get("updated_at") or created
        return cls(
            id=data["id"],
            title=data["title"],
            description=data.get("description", ""),
            priority=data.get("priority", Priority.MEDIUM.value),
            status=data.get("status", Status.PENDING.value),
            tags=data.get("tags", []),
            due_date=data.get("due_date"),
            recurrence=data.get("recurrence"),
            parent_id=data.get("parent_id"),
            subtasks=data.get("subtasks", []),
            created_at=created,
            updated_at=updated,
            completed_at=data.get("completed_at"),
        )
