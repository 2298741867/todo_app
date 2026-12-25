"""Command-line interface for the Todo application."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from typing import TextIO

from todo_app import __version__
from todo_app.models import (
    Priority,
    Recurrence,
    Status,
    TodoItem,
    TodoValidationError,
)
from todo_app.service import VALID_SORT_FIELDS, TodoNotFoundError, TodoService
from todo_app.storage import StorageError, TodoStorage

STATUS_SYMBOLS = {
    Status.PENDING: "[ ]",
    Status.IN_PROGRESS: "[~]",
    Status.COMPLETED: "[x]",
}


def format_todo_row(item: TodoItem) -> str:
    """Format a single TodoItem as a concise one-line summary."""
    symbol = STATUS_SYMBOLS[item.status]
    prio = f"({item.priority.value.upper()})"
    due = f" | due: {item.due_date}" if item.due_date else ""
    rec = f" [repeats: {item.recurrence.value}]" if item.recurrence else ""
    overdue_marker = " [OVERDUE]" if item.is_overdue() else ""
    parent_str = f" [parent: #{item.parent_id}]" if item.parent_id else ""
    done_sub, total_sub = item.subtask_progress()
    sub_str = f" [subtasks: {done_sub}/{total_sub}]" if total_sub > 0 else ""
    tags_str = f" | tags: {', '.join(item.tags)}" if item.tags else ""
    return (
        f"#{item.id:<3} {symbol} {prio:<8} {item.title}"
        f"{due}{rec}{overdue_marker}{parent_str}{sub_str}{tags_str}"
    )


def format_todo_detail(
    item: TodoItem, child_todos: Sequence[TodoItem] | None = None
) -> str:
    """Format a full multi-line view of a single TodoItem."""
    lines = [
        f"ID:           {item.id}",
        f"Title:        {item.title}",
        f"Status:       {item.status.value} {STATUS_SYMBOLS[item.status]}",
        f"Priority:     {item.priority.value}",
        f"Description:  {item.description or '-'}",
        f"Tags:         {', '.join(item.tags) if item.tags else '-'}",
        f"Due Date:     {item.due_date or '-'}{' (OVERDUE)' if item.is_overdue() else ''}",
        f"Recurrence:   {item.recurrence.value if item.recurrence else '-'}",
        f"Parent ID:    {f'#{item.parent_id}' if item.parent_id else '-'}",
        f"Created At:   {item.created_at}",
        f"Updated At:   {item.updated_at}",
        f"Completed At: {item.completed_at or '-'}",
    ]
    if item.subtasks:
        done_sub, total_sub = item.subtask_progress()
        lines.append(f"Subtasks ({done_sub}/{total_sub}):")
        for sub in item.subtasks:
            mark = "[x]" if sub.completed else "[ ]"
            lines.append(f"  {sub.id}. {mark} {sub.title}")
    if child_todos:
        lines.append(f"Child Todos ({len(child_todos)}):")
        for child in child_todos:
            lines.append(f"  {format_todo_row(child)}")
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    """Construct and return the CLI ArgumentParser."""
    parser = argparse.ArgumentParser(
        prog="todo",
        description="A full-featured command-line Todo application.",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"%(prog)s {__version__}",
    )
    parser.add_argument(
        "-f",
        "--storage",
        dest="storage_path",
        default=None,
        help="Path to the JSON storage file (overrides TODO_STORAGE_PATH).",
    )

    subparsers = parser.add_subparsers(dest="command", metavar="<command>")

    # add
    add_p = subparsers.add_parser("add", help="Add a new todo item.")
    add_p.add_argument("title", help="Title of the todo item.")
    add_p.add_argument(
        "-d", "--description", default="", help="Optional detailed description."
    )
    add_p.add_argument(
        "-p",
        "--priority",
        default="medium",
        choices=[p.value for p in Priority],
        help="Priority level (default: medium).",
    )
    add_p.add_argument(
        "-t", "--tags", default="", help="Comma-separated list of tags."
    )
    add_p.add_argument(
        "--due",
        dest="due_date",
        default=None,
        help="Due date (YYYY-MM-DD or natural: today, tomorrow, +3d, next monday).",
    )
    add_p.add_argument(
        "--recurrence",
        "-R",
        default=None,
        choices=[r.value for r in Recurrence],
        help="Recurrence interval (daily, weekly, monthly, yearly).",
    )
    add_p.add_argument(
        "--parent",
        dest="parent_id",
        type=int,
        default=None,
        help="Parent todo ID if this is a child task.",
    )
    add_p.add_argument(
        "--subtask",
        dest="subtasks",
        action="append",
        default=None,
        help="Embedded checklist subtask title (can be specified multiple times).",
    )
    add_p.add_argument(
        "--json", action="store_true", help="Output created item as JSON."
    )

    # list
    list_p = subparsers.add_parser("list", aliases=["ls"], help="List todo items.")
    list_p.add_argument(
        "-s",
        "--status",
        default=None,
        choices=[s.value for s in Status],
        help="Filter by status.",
    )
    list_p.add_argument(
        "-p",
        "--priority",
        default=None,
        choices=[p.value for p in Priority],
        help="Filter by priority.",
    )
    list_p.add_argument("-t", "--tag", default=None, help="Filter by tag.")
    list_p.add_argument(
        "-q",
        "--search",
        default=None,
        help="Search in title, description, tags, or subtasks.",
    )
    list_p.add_argument(
        "--overdue", action="store_true", help="Show only overdue items."
    )
    list_p.add_argument(
        "--due",
        dest="due_date",
        default=None,
        help="Filter by exact due date (YYYY-MM-DD or natural date).",
    )
    list_p.add_argument(
        "--due-before",
        dest="due_before",
        default=None,
        help="Filter items due on or before date (YYYY-MM-DD or natural date).",
    )
    list_p.add_argument(
        "--due-after",
        dest="due_after",
        default=None,
        help="Filter items due on or after date (YYYY-MM-DD or natural date).",
    )
    list_p.add_argument(
        "--recurrence",
        "-R",
        default=None,
        choices=[r.value for r in Recurrence],
        help="Filter by specific recurrence interval.",
    )
    list_p.add_argument(
        "--recurring",
        action="store_true",
        help="Show only recurring items.",
    )
    list_p.add_argument(
        "--parent",
        dest="parent_id",
        type=int,
        default=None,
        help="Filter by parent todo ID.",
    )
    list_p.add_argument(
        "--top-level",
        action="store_true",
        help="Show only top-level todo items (without a parent).",
    )
    list_p.add_argument(
        "--sort",
        dest="sort_by",
        default="id",
        choices=list(VALID_SORT_FIELDS),
        help="Field to sort by (default: id).",
    )
    list_p.add_argument(
        "-r", "--reverse", action="store_true", help="Sort in descending order."
    )
    list_p.add_argument(
        "--json", action="store_true", help="Output list as JSON."
    )

    # show
    show_p = subparsers.add_parser("show", help="Show details of a todo item.")
    show_p.add_argument("id", type=int, help="ID of the todo item.")
    show_p.add_argument(
        "--json", action="store_true", help="Output item details as JSON."
    )

    # update
    upd_p = subparsers.add_parser("update", help="Update an existing todo item.")
    upd_p.add_argument("id", type=int, help="ID of the todo item to update.")
    upd_p.add_argument("--title", default=None, help="New title.")
    upd_p.add_argument("-d", "--description", default=None, help="New description.")
    upd_p.add_argument(
        "-p",
        "--priority",
        default=None,
        choices=[p.value for p in Priority],
        help="New priority level.",
    )
    upd_p.add_argument(
        "-s",
        "--status",
        default=None,
        choices=[s.value for s in Status],
        help="New status.",
    )
    upd_p.add_argument(
        "-t", "--tags", default=None, help="New comma-separated tags (replaces existing)."
    )
    upd_p.add_argument(
        "--due", dest="due_date", default=None, help="New due date (YYYY-MM-DD)."
    )
    upd_p.add_argument(
        "--clear-due",
        action="store_true",
        help="Clear the due date on the item.",
    )
    upd_p.add_argument(
        "--recurrence",
        "-R",
        default=None,
        choices=[r.value for r in Recurrence],
        help="New recurrence interval.",
    )
    upd_p.add_argument(
        "--clear-recurrence",
        action="store_true",
        help="Clear the recurrence interval on the item.",
    )
    upd_p.add_argument(
        "--parent",
        dest="parent_id",
        type=int,
        default=None,
        help="New parent todo ID.",
    )
    upd_p.add_argument(
        "--clear-parent",
        action="store_true",
        help="Detach this item from its parent todo.",
    )
    upd_p.add_argument(
        "--json", action="store_true", help="Output updated item as JSON."
    )

    # start
    start_p = subparsers.add_parser("start", help="Mark a todo item as in_progress.")
    start_p.add_argument("id", type=int, help="ID of the todo item.")

    # done / complete
    done_p = subparsers.add_parser(
        "done", aliases=["complete"], help="Mark a todo item as completed."
    )
    done_p.add_argument("id", type=int, help="ID of the todo item.")
    done_p.add_argument(
        "--cascade",
        action="store_true",
        help="Also complete all embedded subtasks and descendant child todos.",
    )

    # reopen
    reopen_p = subparsers.add_parser(
        "reopen", help="Reopen a todo item back to pending."
    )
    reopen_p.add_argument("id", type=int, help="ID of the todo item.")

    # delete / rm
    del_p = subparsers.add_parser(
        "delete", aliases=["rm"], help="Delete a todo item by ID."
    )
    del_p.add_argument("id", type=int, help="ID of the todo item.")
    del_p.add_argument(
        "--cascade",
        action="store_true",
        help="Also delete all descendant child todos.",
    )

    # subtask
    sub_p = subparsers.add_parser(
        "subtask", help="Manage embedded checklist subtasks on a todo item."
    )
    sub_subparsers = sub_p.add_subparsers(
        dest="subtask_command", metavar="<subtask-action>"
    )

    sub_add = sub_subparsers.add_parser("add", help="Add a subtask to a todo item.")
    sub_add.add_argument("todo_id", type=int, help="ID of the parent todo item.")
    sub_add.add_argument("title", help="Title of the subtask.")
    sub_add.add_argument(
        "--json", action="store_true", help="Output created subtask as JSON."
    )

    sub_list = sub_subparsers.add_parser(
        "list", aliases=["ls"], help="List subtasks of a todo item."
    )
    sub_list.add_argument("todo_id", type=int, help="ID of the parent todo item.")
    sub_list.add_argument(
        "--json", action="store_true", help="Output subtasks as JSON."
    )

    sub_done = sub_subparsers.add_parser(
        "done", aliases=["complete"], help="Mark a subtask as completed."
    )
    sub_done.add_argument("todo_id", type=int, help="ID of the parent todo item.")
    sub_done.add_argument("subtask_id", type=int, help="ID of the subtask.")

    sub_reopen = sub_subparsers.add_parser(
        "reopen", help="Reopen a completed subtask."
    )
    sub_reopen.add_argument("todo_id", type=int, help="ID of the parent todo item.")
    sub_reopen.add_argument("subtask_id", type=int, help="ID of the subtask.")

    sub_upd = sub_subparsers.add_parser("update", help="Rename a subtask.")
    sub_upd.add_argument("todo_id", type=int, help="ID of the parent todo item.")
    sub_upd.add_argument("subtask_id", type=int, help="ID of the subtask.")
    sub_upd.add_argument("--title", required=True, help="New subtask title.")

    sub_rm = sub_subparsers.add_parser(
        "remove", aliases=["rm", "delete"], help="Remove a subtask from a todo item."
    )
    sub_rm.add_argument("todo_id", type=int, help="ID of the parent todo item.")
    sub_rm.add_argument("subtask_id", type=int, help="ID of the subtask.")

    # clear-completed
    subparsers.add_parser(
        "clear-completed", help="Delete all completed todo items."
    )

    # stats
    stats_p = subparsers.add_parser("stats", help="Display todo statistics.")
    stats_p.add_argument(
        "--json", action="store_true", help="Output statistics as JSON."
    )

    # export
    exp_p = subparsers.add_parser("export", help="Export todos to a JSON or CSV file.")
    exp_p.add_argument("filepath", help="Destination file path.")
    exp_p.add_argument(
        "--format",
        dest="fmt",
        default="json",
        choices=["json", "csv"],
        help="Export format (default: json).",
    )

    # import
    imp_p = subparsers.add_parser("import", help="Import todos from a JSON file.")
    imp_p.add_argument("filepath", help="Source JSON file path.")

    # web
    web_p = subparsers.add_parser("web", help="Start the local web application server.")
    web_p.add_argument(
        "--port",
        type=int,
        default=8080,
        help="Port number to listen on (default: 8080).",
    )
    web_p.add_argument(
        "--host",
        default="127.0.0.1",
        help="Host address to bind to (default: 127.0.0.1).",
    )
    web_p.add_argument(
        "--open",
        action="store_true",
        dest="open_browser",
        help="Automatically open the web application in the default browser.",
    )

    return parser


def main(
    argv: Sequence[str] | None = None,
    stdout: TextIO | None = None,
    stderr: TextIO | None = None,
) -> int:
    """Run the CLI with given arguments and streams, returning an exit code."""
    out = stdout if stdout is not None else sys.stdout
    err = stderr if stderr is not None else sys.stderr
    parser = build_parser()
    args = parser.parse_args(argv)

    if not args.command:
        parser.print_help(file=out)
        return 0

    storage = TodoStorage(args.storage_path)
    service = TodoService(storage)

    try:
        if args.command == "add":
            item = service.add_todo(
                title=args.title,
                description=args.description,
                priority=args.priority,
                tags=args.tags,
                due_date=args.due_date,
                recurrence=args.recurrence,
                parent_id=args.parent_id,
                subtasks=args.subtasks,
            )
            if args.json:
                print(json.dumps(item.to_dict(), indent=2), file=out)
            else:
                print(f"Added todo #{item.id}: {item.title}", file=out)
            return 0

        if args.command in ("list", "ls"):
            items = service.list_todos(
                status=args.status,
                priority=args.priority,
                tag=args.tag,
                search=args.search,
                overdue_only=args.overdue,
                due_date=args.due_date,
                due_before=args.due_before,
                due_after=args.due_after,
                recurrence=args.recurrence,
                recurring_only=args.recurring,
                parent_id=args.parent_id,
                top_level_only=args.top_level,
                sort_by=args.sort_by,
                reverse=args.reverse,
            )
            if args.json:
                print(
                    json.dumps([item.to_dict() for item in items], indent=2),
                    file=out,
                )
            elif not items:
                print("No todo items found.", file=out)
            else:
                for item in items:
                    print(format_todo_row(item), file=out)
                print(f"\nTotal: {len(items)} item(s)", file=out)
            return 0

        if args.command == "show":
            item = service.get_todo(args.id)
            children = service.get_subtasks(args.id)
            if args.json:
                payload = item.to_dict()
                payload["child_todos"] = [c.to_dict() for c in children]
                print(json.dumps(payload, indent=2), file=out)
            else:
                print(format_todo_detail(item, child_todos=children), file=out)
            return 0

        if args.command == "update":
            item = service.update_todo(
                todo_id=args.id,
                title=args.title,
                description=args.description,
                priority=args.priority,
                status=args.status,
                tags=args.tags,
                due_date=args.due_date,
                clear_due_date=args.clear_due,
                recurrence=args.recurrence,
                clear_recurrence=args.clear_recurrence,
                parent_id=args.parent_id,
                clear_parent=args.clear_parent,
            )
            if args.json:
                print(json.dumps(item.to_dict(), indent=2), file=out)
            else:
                print(f"Updated todo #{item.id}: {item.title}", file=out)
            return 0

        if args.command == "start":
            item = service.start_todo(args.id)
            print(f"Started todo #{item.id}: {item.title}", file=out)
            return 0

        if args.command in ("done", "complete"):
            item = service.complete_todo(args.id, cascade=args.cascade)
            print(f"Completed todo #{item.id}: {item.title}", file=out)
            return 0

        if args.command == "reopen":
            item = service.reopen_todo(args.id)
            print(f"Reopened todo #{item.id}: {item.title}", file=out)
            return 0

        if args.command in ("delete", "rm"):
            item = service.delete_todo(args.id, cascade=args.cascade)
            print(f"Deleted todo #{item.id}: {item.title}", file=out)
            return 0

        if args.command == "subtask":
            if args.subtask_command == "add":
                sub = service.add_subtask(args.todo_id, args.title)
                if args.json:
                    print(json.dumps(sub.to_dict(), indent=2), file=out)
                else:
                    print(
                        f"Added subtask #{sub.id} to todo #{args.todo_id}: {sub.title}",
                        file=out,
                    )
                return 0

            if args.subtask_command in ("list", "ls"):
                item = service.get_todo(args.todo_id)
                if args.json:
                    print(
                        json.dumps([s.to_dict() for s in item.subtasks], indent=2),
                        file=out,
                    )
                elif not item.subtasks:
                    print(f"No subtasks for todo #{args.todo_id}.", file=out)
                else:
                    for sub in item.subtasks:
                        mark = "[x]" if sub.completed else "[ ]"
                        print(f"{sub.id}. {mark} {sub.title}", file=out)
                return 0

            if args.subtask_command in ("done", "complete"):
                sub = service.complete_subtask(args.todo_id, args.subtask_id)
                print(
                    f"Completed subtask #{sub.id} in todo #{args.todo_id}: {sub.title}",
                    file=out,
                )
                return 0

            if args.subtask_command == "reopen":
                sub = service.reopen_subtask(args.todo_id, args.subtask_id)
                print(
                    f"Reopened subtask #{sub.id} in todo #{args.todo_id}: {sub.title}",
                    file=out,
                )
                return 0

            if args.subtask_command == "update":
                sub = service.update_subtask(
                    args.todo_id, args.subtask_id, title=args.title
                )
                print(
                    f"Updated subtask #{sub.id} in todo #{args.todo_id}: {sub.title}",
                    file=out,
                )
                return 0

            if args.subtask_command in ("remove", "rm", "delete"):
                sub = service.remove_subtask(args.todo_id, args.subtask_id)
                print(
                    f"Removed subtask #{sub.id} from todo #{args.todo_id}: {sub.title}",
                    file=out,
                )
                return 0

            print("Error: Specify a subtask action (add, list, done, reopen, update, remove).", file=err)
            return 1

        if args.command == "clear-completed":
            removed = service.clear_completed()
            print(f"Cleared {removed} completed todo(s).", file=out)
            return 0

        if args.command == "stats":
            stats = service.get_stats()
            if args.json:
                print(json.dumps(stats, indent=2), file=out)
            else:
                print("Todo Statistics", file=out)
                print("---------------", file=out)
                print(f"Total:           {stats['total']}", file=out)
                print(f"Pending:         {stats['pending']}", file=out)
                print(f"In Progress:     {stats['in_progress']}", file=out)
                print(f"Completed:       {stats['completed']}", file=out)
                print(f"Overdue:         {stats['overdue']}", file=out)
                print(f"Recurring:       {stats['recurring']}", file=out)
                print(
                    f"Subtasks:        {stats['subtasks_completed']}/{stats['subtasks_total']} completed",
                    file=out,
                )
                print(f"Completion Rate: {stats['completion_rate']}%", file=out)
                prio = stats["by_priority"]
                print(
                    f"By Priority:     low={prio['low']}, medium={prio['medium']}, high={prio['high']}",
                    file=out,
                )
                if stats["by_tag"]:
                    tags_summary = ", ".join(
                        f"{k} ({v})" for k, v in stats["by_tag"].items()
                    )
                    print(f"By Tag:          {tags_summary}", file=out)
            return 0

        if args.command == "export":
            count = service.export_todos(args.filepath, fmt=args.fmt)
            print(
                f"Exported {count} todo(s) to '{args.filepath}' ({args.fmt}).",
                file=out,
            )
            return 0

        if args.command == "import":
            count = service.import_todos(args.filepath)
            print(
                f"Imported {count} todo(s) from '{args.filepath}'.",
                file=out,
            )
            return 0

        if args.command == "web":
            from todo_app.web import run_server

            if getattr(args, "open_browser", False):
                import webbrowser

                webbrowser.open(f"http://{args.host}:{args.port}")
            run_server(host=args.host, port=args.port, service=service)
            return 0

    except (TodoValidationError, TodoNotFoundError, StorageError) as exc:
        print(f"Error: {exc}", file=err)
        return 1

    return 0  # pragma: no cover
