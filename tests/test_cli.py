"""Unit tests for todo_app.cli and todo_app.__main__."""

from __future__ import annotations

import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from todo_app.__main__ import run
from todo_app.cli import format_todo_detail, format_todo_row, main
from todo_app.models import Recurrence, Subtask, TodoItem


class TestCLI(unittest.TestCase):
    """Tests for CLI commands and formatting."""

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.storage_file = str(Path(self.temp_dir.name) / "cli_todos.json")

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def run_cli(self, *args: str) -> tuple[int, str, str]:
        out = io.StringIO()
        err = io.StringIO()
        full_args = ["-f", self.storage_file, *args]
        code = main(full_args, stdout=out, stderr=err)
        return code, out.getvalue(), err.getvalue()

    def test_no_command_prints_help(self) -> None:
        out = io.StringIO()
        err = io.StringIO()
        code = main([], stdout=out, stderr=err)
        self.assertEqual(code, 0)
        self.assertIn("usage: todo", out.getvalue())

    def test_format_helpers(self) -> None:
        overdue_item = TodoItem(
            id=1,
            title="Fix bug",
            description="Critical fix",
            priority="high",
            tags=["bug", "prod"],
            due_date="2000-01-01",
            recurrence=Recurrence.WEEKLY,
            parent_id=10,
            subtasks=[
                Subtask(id=1, title="Reproduce", completed=True),
                Subtask(id=2, title="Patch", completed=False),
            ],
        )
        row = format_todo_row(overdue_item)
        self.assertIn("[OVERDUE]", row)
        self.assertIn("[repeats: weekly]", row)
        self.assertIn("[parent: #10]", row)
        self.assertIn("[subtasks: 1/2]", row)
        self.assertIn("tags: bug, prod", row)

        child_item = TodoItem(id=2, title="Child task", parent_id=1)
        detail = format_todo_detail(overdue_item, child_todos=[child_item])
        self.assertIn("(OVERDUE)", detail)
        self.assertIn("Critical fix", detail)
        self.assertIn("Recurrence:   weekly", detail)
        self.assertIn("Parent ID:    #10", detail)
        self.assertIn("Subtasks (1/2):", detail)
        self.assertIn("1. [x] Reproduce", detail)
        self.assertIn("2. [ ] Patch", detail)
        self.assertIn("Child Todos (1):", detail)
        self.assertIn("Child task", detail)

        plain_detail = format_todo_detail(child_item)
        self.assertNotIn("Subtasks (", plain_detail)
        self.assertNotIn("Child Todos (", plain_detail)

    def test_add_list_show_update_lifecycle(self) -> None:
        # Empty list
        code, out, _ = self.run_cli("list")
        self.assertEqual(code, 0)
        self.assertIn("No todo items found.", out)

        # Add text output with recurrence & subtasks
        code, out, _ = self.run_cli(
            "add",
            "Build CLI",
            "-d",
            "Write argparse CLI",
            "-p",
            "high",
            "-t",
            "python,cli",
            "--due",
            "2026-12-31",
            "-R",
            "weekly",
            "--subtask",
            "Step A",
            "--subtask",
            "Step B",
        )
        self.assertEqual(code, 0)
        self.assertIn("Added todo #1: Build CLI", out)

        # Add JSON output with parent
        code, out, _ = self.run_cli("add", "Write tests", "--parent", "1", "--json")
        self.assertEqual(code, 0)
        created = json.loads(out)
        self.assertEqual(created["id"], 2)
        self.assertEqual(created["title"], "Write tests")
        self.assertEqual(created["parent_id"], 1)

        # List text output
        code, out, _ = self.run_cli("list", "--recurring")
        self.assertEqual(code, 0)
        self.assertIn("Build CLI", out)
        self.assertIn("Total: 1 item(s)", out)

        # List with due date filters
        code, out, _ = self.run_cli(
            "list",
            "--due",
            "2026-12-31",
            "--due-before",
            "2026-12-31",
            "--due-after",
            "2026-12-01",
        )
        self.assertEqual(code, 0)
        self.assertIn("Build CLI", out)

        # List JSON output
        code, out, _ = self.run_cli("ls", "--json")
        self.assertEqual(code, 0)
        items = json.loads(out)
        self.assertEqual(len(items), 2)

        # Show text & JSON (includes child_todos)
        code, out, _ = self.run_cli("show", "1")
        self.assertEqual(code, 0)
        self.assertIn("Title:        Build CLI", out)
        self.assertIn("Child Todos (1):", out)

        code, out, _ = self.run_cli("show", "1", "--json")
        self.assertEqual(code, 0)
        shown = json.loads(out)
        self.assertEqual(shown["id"], 1)
        self.assertEqual(len(shown["child_todos"]), 1)

        # Update text & JSON (including clear-recurrence and clear-parent)
        code, out, _ = self.run_cli(
            "update", "1", "--title", "Build Awesome CLI", "--clear-recurrence"
        )
        self.assertEqual(code, 0)
        self.assertIn("Updated todo #1: Build Awesome CLI", out)

        code, out, _ = self.run_cli(
            "update", "2", "-p", "low", "--clear-parent", "--json"
        )
        self.assertEqual(code, 0)
        upd_json = json.loads(out)
        self.assertEqual(upd_json["priority"], "low")
        self.assertIsNone(upd_json["parent_id"])

        # Start, done, reopen
        code, out, _ = self.run_cli("start", "1")
        self.assertEqual(code, 0)
        self.assertIn("Started todo #1", out)

        code, out, _ = self.run_cli("done", "1", "--cascade")
        self.assertEqual(code, 0)
        self.assertIn("Completed todo #1", out)

        code, out, _ = self.run_cli("reopen", "1")
        self.assertEqual(code, 0)
        self.assertIn("Reopened todo #1", out)

        # Complete #2 and clear-completed
        self.run_cli("complete", "2")
        code, out, _ = self.run_cli("clear-completed")
        self.assertEqual(code, 0)
        self.assertIn("Cleared 1 completed todo(s).", out)

        # Delete #1
        code, out, _ = self.run_cli("delete", "1", "--cascade")
        self.assertEqual(code, 0)
        self.assertIn("Deleted todo #1", out)

    def test_subtask_cli_commands(self) -> None:
        self.run_cli("add", "Parent Todo")

        # Empty subtask list
        code, out, _ = self.run_cli("subtask", "list", "1")
        self.assertEqual(code, 0)
        self.assertIn("No subtasks for todo #1.", out)

        # Subtask add (text and JSON)
        code, out, _ = self.run_cli("subtask", "add", "1", "First step")
        self.assertEqual(code, 0)
        self.assertIn("Added subtask #1 to todo #1: First step", out)

        code, out, _ = self.run_cli("subtask", "add", "1", "Second step", "--json")
        self.assertEqual(code, 0)
        sub_data = json.loads(out)
        self.assertEqual(sub_data["id"], 2)

        # Subtask done & reopen
        code, out, _ = self.run_cli("subtask", "done", "1", "1")
        self.assertEqual(code, 0)
        self.assertIn("Completed subtask #1 in todo #1: First step", out)

        # Subtask list with both completed and pending items (text & JSON)
        code, out, _ = self.run_cli("subtask", "ls", "1")
        self.assertEqual(code, 0)
        self.assertIn("1. [x] First step", out)
        self.assertIn("2. [ ] Second step", out)

        code, out, _ = self.run_cli("subtask", "list", "1", "--json")
        self.assertEqual(code, 0)
        self.assertEqual(len(json.loads(out)), 2)

        code, out, _ = self.run_cli("subtask", "reopen", "1", "1")
        self.assertEqual(code, 0)
        self.assertIn("Reopened subtask #1 in todo #1: First step", out)

        # Subtask update
        code, out, _ = self.run_cli(
            "subtask", "update", "1", "1", "--title", "Updated first step"
        )
        self.assertEqual(code, 0)
        self.assertIn("Updated subtask #1 in todo #1: Updated first step", out)

        # Subtask remove
        code, out, _ = self.run_cli("subtask", "remove", "1", "1")
        self.assertEqual(code, 0)
        self.assertIn("Removed subtask #1 from todo #1: Updated first step", out)

        # Missing subtask subcommand
        code, _, err = self.run_cli("subtask")
        self.assertEqual(code, 1)
        self.assertIn("Error: Specify a subtask action", err)

    def test_stats_export_and_import_cli(self) -> None:
        # Stats with no tags first
        self.run_cli("add", "Untagged task")
        code, out, _ = self.run_cli("stats")
        self.assertEqual(code, 0)
        self.assertIn("Todo Statistics", out)
        self.assertIn("Recurring:       0", out)
        self.assertIn("Subtasks:        0/0 completed", out)
        self.assertNotIn("By Tag:", out)

        # Add tagged item and check stats again
        self.run_cli("add", "Tagged task", "-t", "alpha")
        code, out, _ = self.run_cli("stats")
        self.assertEqual(code, 0)
        self.assertIn("By Tag:          alpha (1)", out)

        code, out, _ = self.run_cli("stats", "--json")
        self.assertEqual(code, 0)
        stats_data = json.loads(out)
        self.assertEqual(stats_data["total"], 2)

        # Export & Import
        export_path = str(Path(self.temp_dir.name) / "exported.json")
        code, out, _ = self.run_cli("export", export_path, "--format", "json")
        self.assertEqual(code, 0)
        self.assertIn("Exported 2 todo(s)", out)

        code, out, _ = self.run_cli("import", export_path)
        self.assertEqual(code, 0)
        self.assertIn("Imported 2 todo(s)", out)

    def test_cli_error_handling(self) -> None:
        code, _, err = self.run_cli("show", "999")
        self.assertEqual(code, 1)
        self.assertIn("Error: Todo #999 not found.", err)

        code, _, err = self.run_cli("add", "   ")
        self.assertEqual(code, 1)
        self.assertIn("Error: Title cannot be empty.", err)

    def test_main_entry_point_run(self) -> None:
        with patch("sys.argv", ["todo", "-f", self.storage_file, "list"]):
            with patch("sys.stdout", new_callable=io.StringIO):
                with self.assertRaises(SystemExit) as ctx:
                    run()
                self.assertEqual(ctx.exception.code, 0)

    def test_web_command_starts_server(self) -> None:
        with patch("todo_app.web.run_server") as run_server:
            code, _, err = self.run_cli("web", "--port", "8099", "--host", "127.0.0.1")
        self.assertEqual(code, 0)
        self.assertEqual(err, "")
        run_server.assert_called_once()
        kwargs = run_server.call_args.kwargs
        self.assertEqual(kwargs["host"], "127.0.0.1")
        self.assertEqual(kwargs["port"], 8099)

    def test_web_command_open_browser(self) -> None:
        with (
            patch("todo_app.web.run_server") as run_server,
            patch("webbrowser.open") as open_browser,
        ):
            code, _, _ = self.run_cli("web", "--port", "8099", "--open")
        self.assertEqual(code, 0)
        open_browser.assert_called_once_with("http://127.0.0.1:8099")
        run_server.assert_called_once()
