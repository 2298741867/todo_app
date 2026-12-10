# Python CLI Todo Application (`todo_app`)

A full-featured, zero-dependency command-line Todo manager written in Python with 100% unit and branch test coverage.

## Features
- **Global CLI (`todo`)**: Packaged with `pyproject.toml` so `todo` runs from anywhere after `pip install -e .`.
- **CRUD Operations**: Add, list, view details, update, and delete todo items.
- **Natural-Language Due Dates**: Pass ISO dates (`YYYY-MM-DD`), relative keywords (`today`, `tomorrow`/`tmr`, `yesterday`), compact offsets (`+3d`, `-1d`, `+2w`, `+1m`, `+1y`), phrase offsets (`"in 3 days"`, `"in 2 weeks"`), or weekday expressions (`monday`, `next friday`, `this monday`).
- **Date-Range Filtering**: Filter `todo list` by exact due date (`--due`), upper bound (`--due-before`), lower bound (`--due-after`), or `--overdue`.
- **Lifecycle Management**: Track status (`pending`, `in_progress`, `completed`) with `start`, `done`/`complete`, `reopen`, and `clear-completed`.
- **Recurring Tasks**: Schedule repeating tasks (`daily`, `weekly`, `monthly`, `yearly`) with `--recurrence` (`-R`). Completing a recurring task automatically spawns the next occurrence with an advanced due date and reset checklist subtasks.
- **Subtasks & Task Hierarchy**:
  - **Embedded Checklist Subtasks**: Attach lightweight checklist steps (`--subtask` on `add`, or manage via `todo subtask add|list|done|reopen|update|remove`).
  - **Parent/Child Todo Hierarchy**: Link child todos to a parent todo with `--parent <id>`, inspect child todos in `show`, and cascade completion or deletion with `--cascade`.
- **Rich Metadata**: Priorities (`low`, `medium`, `high`), tags, descriptions, and ISO timestamps.
- **Filtering, Search & Sorting**: Filter by status, priority, tag, overdue state, due date range, recurrence (`--recurrence`, `--recurring`), or hierarchy (`--parent`, `--top-level`); full-text search across title, description, tags, and subtasks; sort by `id`, `priority`, `due_date`, `created_at`, `title`, or `status`.
- **Import & Export**: Export todos to JSON or CSV; import todos from JSON files (preserving parent-child relationships).
- **Statistics**: View completion rate, overdue count, recurring count, subtask progress, and breakdowns by status, priority, and tag (`stats`).
- **JSON Output**: Pass `--json` to `add`, `list`, `show`, `update`, `subtask`, or `stats` for machine-readable output.

## Installation

```bash
cd /data/data/com.termux/files/home/todo_app
pip install -e .
```

## Usage

```bash
# Add todos with natural-language due dates, recurring schedules, and subtasks
todo add "Write project proposal" -p high -t work,planning --due tomorrow --subtask "Draft outline" --subtask "Review budget"
todo add "Pay rent" -p high -t finance --due "next monday" --recurrence monthly
todo add "Follow up with team" --due +3d --parent 1

# Manage embedded subtasks
todo subtask add 1 "Send final PDF"
todo subtask done 1 1
todo subtask list 1

# List & filter todos
todo list
todo list --due tomorrow
todo list --due-after today --due-before +7d
todo list --priority high --sort due_date
todo list --recurring
todo list --top-level
todo list --parent 1
todo list --search proposal

# Inspect a todo (shows subtasks and child todos)
todo show 1

# Lifecycle transitions (with optional --cascade for children & subtasks)
todo start 1
todo done 1 --cascade
todo reopen 1

# Update fields
todo update 2 --title "Pay monthly rent" --due "in 2 weeks" -R monthly

# View statistics
todo stats

# Export & Import
todo export backup.json --format json
todo export backup.csv --format csv
todo import backup.json

# Delete or clear completed
todo delete 1 --cascade
todo clear-completed
```

## Running Tests & Coverage

```bash
cd /data/data/com.termux/files/home/todo_app
python3 -m coverage run --branch --source=todo_app -m unittest discover -s tests -v
python3 -m coverage report -m
```
