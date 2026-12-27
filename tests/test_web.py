"""Unit and integration tests for the Todo Web Server and REST API."""

import json
import socket
import tempfile
import threading
import unittest
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from importlib.resources import files
from pathlib import Path

from todo_app.cli import build_parser
from todo_app.service import TodoService
from todo_app.storage import TodoStorage
from todo_app.web import create_server


class TestWebServer(unittest.TestCase):
    """Test suite for the Web UI and REST API."""

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.storage_path = Path(self.temp_dir.name) / "todos.json"
        self.storage = TodoStorage(self.storage_path)
        self.service = TodoService(self.storage)

        # Start server on ephemeral port (port 0)
        self.server = create_server(host="127.0.0.1", port=0, service=self.service)
        self.port = self.server.server_address[1]
        self.base_url = f"http://127.0.0.1:{self.port}"

        self.server_thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.server_thread.start()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.temp_dir.cleanup()

    def _request(
        self,
        method: str,
        path: str,
        data: dict | None = None,
    ) -> tuple[int, dict | str, dict]:
        url = f"{self.base_url}{path}"
        headers = {"Content-Type": "application/json"}
        body = json.dumps(data).encode("utf-8") if data is not None else None

        req = urllib.request.Request(url, data=body, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req) as response:
                status = response.status
                raw = response.read().decode("utf-8")
                resp_headers = dict(response.headers)
                try:
                    payload = json.loads(raw)
                except Exception:
                    payload = raw
                return status, payload, resp_headers
        except urllib.error.HTTPError as err:
            try:
                raw = err.read().decode("utf-8")
                resp_headers = dict(err.headers)
                try:
                    payload = json.loads(raw)
                except Exception:
                    payload = raw
                return err.code, payload, resp_headers
            finally:
                err.close()

    def test_get_static_index(self) -> None:
        """Verify serving the Single-Page Application dashboard."""
        status, content, headers = self._request("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn("text/html", headers.get("Content-Type", ""))
        self.assertIn("Todo App", content)
        self.assertIn("Zero-Dependency Web Dashboard", content)
        packaged = files("todo_app").joinpath("static/index.html").read_text(encoding="utf-8")
        self.assertIn("Todo App Dashboard", packaged)

    def test_options_cors(self) -> None:
        """Verify CORS preflight OPTIONS request returns 204 with headers."""
        status, _, headers = self._request("OPTIONS", "/api/todos")
        self.assertEqual(status, 204)
        self.assertEqual(headers.get("Access-Control-Allow-Origin"), "*")

    def test_empty_todos_list(self) -> None:
        """Verify GET /api/todos initially returns empty list."""
        status, data, _ = self._request("GET", "/api/todos")
        self.assertEqual(status, 200)
        self.assertEqual(data, [])

    def test_crud_todo_lifecycle(self) -> None:
        """Test full CRUD lifecycle of a Todo item."""
        # 1. Create Todo
        create_payload = {
            "title": "Build Web API",
            "description": "Standard library REST server",
            "priority": "high",
            "due_date": "2030-01-01",
            "tags": ["web", "api"],
            "subtasks": ["Define endpoints", "Write tests"],
        }
        status, item, _ = self._request("POST", "/api/todos", create_payload)
        self.assertEqual(status, 201)
        self.assertEqual(item["id"], 1)
        self.assertEqual(item["title"], "Build Web API")
        self.assertEqual(item["priority"], "high")
        self.assertEqual(len(item["subtasks"]), 2)

        # 2. Get Todo Details
        status, fetched, _ = self._request("GET", "/api/todos/1")
        self.assertEqual(status, 200)
        self.assertEqual(fetched["id"], 1)
        self.assertIn("child_todos", fetched)

        # 3. Update Todo (PATCH)
        update_payload = {"title": "Build Awesome Web API", "priority": "medium"}
        status, updated, _ = self._request("PATCH", "/api/todos/1", update_payload)
        self.assertEqual(status, 200)
        self.assertIsInstance(updated, dict)
        self.assertEqual(updated["title"], "Build Awesome Web API")
        self.assertEqual(updated["priority"], "medium")

        # 4. Filter & Search in GET /api/todos
        status, results, _ = self._request("GET", "/api/todos?search=awesome&priority=medium")
        self.assertEqual(status, 200)
        self.assertEqual(len(results), 1)

        # 5. Complete Todo
        status, completed, _ = self._request("POST", "/api/todos/1/complete", {})
        self.assertEqual(status, 200)
        self.assertEqual(completed["status"], "completed")

        # 6. Delete Todo
        status, del_resp, _ = self._request("DELETE", "/api/todos/1")
        self.assertEqual(status, 200)
        self.assertTrue(del_resp["deleted"])

        # 7. Verify 404 after deletion
        status, not_found, _ = self._request("GET", "/api/todos/1")
        self.assertEqual(status, 404)

    def test_subtask_endpoints(self) -> None:
        """Test adding, updating, and removing subtasks."""
        # Create a todo first
        _, todo, _ = self._request("POST", "/api/todos", {"title": "Parent Todo"})
        todo_id = todo["id"]

        # Add subtask
        status, subtask, _ = self._request(
            "POST", f"/api/todos/{todo_id}/subtasks", {"title": "Checklist step 1"}
        )
        self.assertEqual(status, 201)
        self.assertEqual(subtask["id"], 1)
        self.assertFalse(subtask["completed"])

        # Patch subtask (complete it)
        status, patched_sub, _ = self._request(
            "PATCH", f"/api/todos/{todo_id}/subtasks/1", {"completed": True}
        )
        self.assertEqual(status, 200)
        self.assertTrue(patched_sub["completed"])

        # Delete subtask
        status, del_res, _ = self._request(
            "DELETE", f"/api/todos/{todo_id}/subtasks/1"
        )
        self.assertEqual(status, 200)
        self.assertTrue(del_res["deleted"])

    def test_stats_endpoint(self) -> None:
        """Test GET /api/stats endpoint."""
        self._request("POST", "/api/todos", {"title": "Task 1", "priority": "high"})
        self._request("POST", "/api/todos", {"title": "Task 2", "priority": "low"})

        status, stats, _ = self._request("GET", "/api/stats")
        self.assertEqual(status, 200)
        self.assertEqual(stats["total"], 2)
        self.assertEqual(stats["pending"], 2)
        self.assertEqual(stats["completed"], 0)
        self.assertEqual(stats["by_priority"]["high"], 1)
        self.assertEqual(stats["by_priority"]["low"], 1)

    def test_error_handling(self) -> None:
        """Test validation and not-found error handling."""
        # Missing title
        status, err_resp, _ = self._request("POST", "/api/todos", {"title": ""})
        self.assertEqual(status, 400)
        self.assertIn("error", err_resp)

        # Invalid route
        status, err_resp, _ = self._request("GET", "/api/unknown_route")
        self.assertEqual(status, 404)

        status, err_resp, _ = self._request("GET", "/api/todos?parent_id=abc")
        self.assertEqual(status, 400)
        self.assertIn("parent_id", err_resp["error"])

        status, err_resp, _ = self._request("GET", "/api/todos?parent_id=-1")
        self.assertEqual(status, 400)

    def test_patch_can_clear_optional_fields(self) -> None:
        """PATCH nulls should clear due dates, recurrence, and parent links."""
        _, parent, _ = self._request("POST", "/api/todos", {"title": "Parent"})
        _, child, _ = self._request(
            "POST",
            "/api/todos",
            {
                "title": "Child",
                "due_date": "2030-01-01",
                "recurrence": "weekly",
                "parent_id": parent["id"],
            },
        )
        status, updated, _ = self._request(
            "PATCH",
            f"/api/todos/{child['id']}",
            {"due_date": None, "recurrence": None, "parent_id": None},
        )
        self.assertEqual(status, 200)
        self.assertIsNone(updated["due_date"])
        self.assertIsNone(updated["recurrence"])
        self.assertIsNone(updated["parent_id"])

    def test_rejects_negative_content_length(self) -> None:
        """Negative Content-Length must fail fast instead of hanging the server."""
        payload = (
            b"POST /api/todos HTTP/1.1\r\n"
            b"Host: 127.0.0.1\r\n"
            b"Content-Type: application/json\r\n"
            b"Content-Length: -1\r\n"
            b"\r\n"
            b'{"title":"x"}'
        )
        with socket.create_connection(("127.0.0.1", self.port), timeout=3) as sock:
            sock.sendall(payload)
            sock.settimeout(3)
            data = sock.recv(4096).decode("utf-8", "replace")
        self.assertIn("400", data.split("\r\n", 1)[0])
        self.assertIn("Content-Length", data)

    def test_concurrent_creates_are_not_lost(self) -> None:
        """Threaded creates should persist every item without corrupting storage."""

        def create(index: int) -> int:
            status, _, _ = self._request(
                "POST", "/api/todos", {"title": f"concurrent-{index}"}
            )
            return status

        with ThreadPoolExecutor(max_workers=12) as pool:
            statuses = list(pool.map(create, range(30)))

        self.assertTrue(all(status == 201 for status in statuses))
        status, todos, _ = self._request("GET", "/api/todos")
        self.assertEqual(status, 200)
        titles = [item["title"] for item in todos if item["title"].startswith("concurrent-")]
        self.assertEqual(len(titles), 30)
        self.assertEqual(len(set(titles)), 30)

    def test_cli_web_parser(self) -> None:
        """Verify parser handles 'web' subcommand."""
        parser = build_parser()
        args = parser.parse_args(["web", "--port", "9000", "--host", "0.0.0.0", "--open"])
        self.assertEqual(args.command, "web")
        self.assertEqual(args.port, 9000)
        self.assertEqual(args.host, "0.0.0.0")
        self.assertTrue(args.open_browser)


if __name__ == "__main__":
    unittest.main()
