"""HTTP server and REST API for the Todo application."""

from __future__ import annotations

import json
import logging
import re
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from todo_app.models import (
    Priority,
    TodoValidationError,
)
from todo_app.service import TodoNotFoundError, TodoService
from todo_app.storage import StorageError

logger = logging.getLogger("todo_app.web")

STATIC_DIR = Path(__file__).parent / "static"
INDEX_FILE = STATIC_DIR / "index.html"
MAX_JSON_BODY_BYTES = 1_000_000


class TodoRequestHandler(BaseHTTPRequestHandler):
    """Handles HTTP requests for the Todo web application and REST API."""

    service: TodoService

    def log_message(self, format: str, *args: Any) -> None:
        """Override to prevent polluting stderr unless debug is on."""
        logger.debug("%s - - [%s] %s", self.address_string(), self.log_date_time_string(), format % args)

    def _send_cors_headers(self) -> None:
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, PATCH, PUT, DELETE, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, Authorization")

    def _send_json(self, status_code: int, data: Any) -> None:
        body = json.dumps(data, indent=2, ensure_ascii=False).encode("utf-8")
        self.send_response(status_code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self._send_cors_headers()
        self.end_headers()
        self.wfile.write(body)

    def _send_error_json(self, status_code: int, message: str) -> None:
        self._send_json(status_code, {"error": message})

    def _send_html(self, html_content: str) -> None:
        body = html_content.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self._send_cors_headers()
        self.end_headers()
        self.wfile.write(body)

    def _read_json_body(self) -> dict[str, Any]:
        content_length = self.headers.get("Content-Length")
        if not content_length:
            return {}
        try:
            length = int(content_length)
        except ValueError as exc:
            raise TodoValidationError(
                f"Invalid JSON in request body: {exc}"
            ) from exc
        if length < 0:
            raise TodoValidationError("Content-Length must be a non-negative integer.")
        if length > MAX_JSON_BODY_BYTES:
            raise TodoValidationError("Request body is too large.")
        try:
            raw = self.rfile.read(length).decode("utf-8")
            if not raw.strip():
                return {}
            payload = json.loads(raw)
            if not isinstance(payload, dict):
                raise TodoValidationError("Request body must be a JSON object.")
            return payload
        except (ValueError, json.JSONDecodeError) as exc:
            raise TodoValidationError(f"Invalid JSON in request body: {exc}") from exc

    def do_OPTIONS(self) -> None:
        """Handle CORS preflight requests."""
        self.send_response(204)
        self._send_cors_headers()
        self.end_headers()

    def do_GET(self) -> None:
        """Route GET requests for static assets and API endpoints."""
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path.rstrip("/") or "/"
        query = urllib.parse.parse_qs(parsed.query)

        try:
            # 1. Static Web UI
            if path in ("", "/"):
                if INDEX_FILE.exists():
                    html = INDEX_FILE.read_text(encoding="utf-8")
                    self._send_html(html)
                else:
                    self._send_error_json(404, "Static index.html not found.")
                return

            # 2. GET /api/stats
            if path == "/api/stats":
                stats = self.service.get_stats()
                self._send_json(200, stats)
                return

            # 3. GET /api/todos
            if path == "/api/todos":
                status = query.get("status", [None])[0]
                priority = query.get("priority", [None])[0]
                tag = query.get("tag", [None])[0]
                search = query.get("search", [None])[0]
                due_date = query.get("due_date", [None])[0]
                due_before = query.get("due_before", [None])[0]
                due_after = query.get("due_after", [None])[0]
                recurrence = query.get("recurrence", [None])[0]
                sort_by = query.get("sort_by", ["id"])[0] or "id"
                reverse = query.get("reverse", ["false"])[0].lower() in ("true", "1")
                overdue = query.get("overdue", ["false"])[0].lower() in ("true", "1")
                recurring = query.get("recurring", ["false"])[0].lower() in ("true", "1")
                top_level = query.get("top_level", ["false"])[0].lower() in ("true", "1")

                parent_id_str = query.get("parent_id", [None])[0]
                parent_id: int | None = None
                if parent_id_str:
                    try:
                        parent_id = int(parent_id_str)
                    except ValueError as exc:
                        raise TodoValidationError(
                            "parent_id must be a positive integer."
                        ) from exc
                    if parent_id < 1:
                        raise TodoValidationError(
                            "parent_id must be a positive integer."
                        )

                todos = self.service.list_todos(
                    status=status,
                    priority=priority,
                    tag=tag,
                    search=search,
                    overdue_only=overdue,
                    due_date=due_date,
                    due_before=due_before,
                    due_after=due_after,
                    recurrence=recurrence,
                    recurring_only=recurring,
                    parent_id=parent_id,
                    top_level_only=top_level,
                    sort_by=sort_by,
                    reverse=reverse,
                )
                self._send_json(200, [t.to_dict() for t in todos])
                return

            # 4. GET /api/todos/<id>
            match = re.match(r"^/api/todos/(\d+)$", path)
            if match:
                todo_id = int(match.group(1))
                item = self.service.get_todo(todo_id)
                children = self.service.get_subtasks(todo_id)
                payload = item.to_dict()
                payload["child_todos"] = [c.to_dict() for c in children]
                self._send_json(200, payload)
                return

            self._send_error_json(404, f"Endpoint '{path}' not found.")

        except (TodoValidationError, ValueError) as exc:
            self._send_error_json(400, str(exc))
        except TodoNotFoundError as exc:
            self._send_error_json(404, str(exc))
        except StorageError as exc:
            self._send_error_json(500, f"Storage error: {exc}")
        except Exception as exc:  # pragma: no cover
            logger.exception("Unexpected error in GET %s", self.path)
            self._send_error_json(500, f"Internal server error: {exc}")

    def do_POST(self) -> None:
        """Route POST requests for creating todos and subtasks, or state changes."""
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path.rstrip("/")
        query = urllib.parse.parse_qs(parsed.query)

        try:
            payload = self._read_json_body()

            # 1. POST /api/todos
            if path == "/api/todos":
                title = payload.get("title", "")
                item = self.service.add_todo(
                    title=title,
                    description=payload.get("description", ""),
                    priority=payload.get("priority", Priority.MEDIUM.value),
                    tags=payload.get("tags"),
                    due_date=payload.get("due_date"),
                    recurrence=payload.get("recurrence"),
                    parent_id=payload.get("parent_id"),
                    subtasks=payload.get("subtasks"),
                )
                self._send_json(201, item.to_dict())
                return

            # 2. POST /api/todos/<id>/complete
            match_complete = re.match(r"^/api/todos/(\d+)/complete$", path)
            if match_complete:
                todo_id = int(match_complete.group(1))
                cascade = query.get("cascade", ["false"])[0].lower() in ("true", "1") or payload.get("cascade", False)
                item = self.service.complete_todo(todo_id, cascade=cascade)
                self._send_json(200, item.to_dict())
                return

            # 3. POST /api/todos/<id>/subtasks
            match_subtask = re.match(r"^/api/todos/(\d+)/subtasks$", path)
            if match_subtask:
                todo_id = int(match_subtask.group(1))
                title = payload.get("title", "")
                subtask = self.service.add_subtask(todo_id, title=title)
                self._send_json(201, subtask.to_dict())
                return

            self._send_error_json(404, f"Endpoint '{path}' not found.")

        except (TodoValidationError, ValueError) as exc:
            self._send_error_json(400, str(exc))
        except TodoNotFoundError as exc:
            self._send_error_json(404, str(exc))
        except StorageError as exc:
            self._send_error_json(500, f"Storage error: {exc}")
        except Exception as exc:  # pragma: no cover
            logger.exception("Unexpected error in POST %s", self.path)
            self._send_error_json(500, f"Internal server error: {exc}")

    def do_PATCH(self) -> None:
        """Route PATCH requests for updating todos and subtasks."""
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path.rstrip("/")

        try:
            payload = self._read_json_body()

            # 1. PATCH /api/todos/<id>/subtasks/<subtask_id>
            match_sub = re.match(r"^/api/todos/(\d+)/subtasks/(\d+)$", path)
            if match_sub:
                todo_id = int(match_sub.group(1))
                subtask_id = int(match_sub.group(2))
                subtask = self.service.update_subtask(
                    todo_id=todo_id,
                    subtask_id=subtask_id,
                    title=payload.get("title"),
                    completed=payload.get("completed"),
                )
                self._send_json(200, subtask.to_dict())
                return

            # 2. PATCH /api/todos/<id>
            match_todo = re.match(r"^/api/todos/(\d+)$", path)
            if match_todo:
                todo_id = int(match_todo.group(1))
                update_kwargs: dict[str, Any] = {
                    "todo_id": todo_id,
                    "title": payload.get("title"),
                    "description": payload.get("description"),
                    "priority": payload.get("priority"),
                    "status": payload.get("status"),
                    "tags": payload.get("tags"),
                }
                if "due_date" in payload:
                    if payload["due_date"] in (None, ""):
                        update_kwargs["clear_due_date"] = True
                    else:
                        update_kwargs["due_date"] = payload["due_date"]
                if "recurrence" in payload:
                    if payload["recurrence"] in (None, "", "none"):
                        update_kwargs["clear_recurrence"] = True
                    else:
                        update_kwargs["recurrence"] = payload["recurrence"]
                if "parent_id" in payload:
                    if payload["parent_id"] is None:
                        update_kwargs["clear_parent"] = True
                    else:
                        update_kwargs["parent_id"] = payload["parent_id"]
                item = self.service.update_todo(**update_kwargs)
                self._send_json(200, item.to_dict())
                return

            self._send_error_json(404, f"Endpoint '{path}' not found.")

        except (TodoValidationError, ValueError) as exc:
            self._send_error_json(400, str(exc))
        except TodoNotFoundError as exc:
            self._send_error_json(404, str(exc))
        except StorageError as exc:
            self._send_error_json(500, f"Storage error: {exc}")
        except Exception as exc:  # pragma: no cover
            logger.exception("Unexpected error in PATCH %s", self.path)
            self._send_error_json(500, f"Internal server error: {exc}")

    def do_DELETE(self) -> None:
        """Route DELETE requests for removing todos and subtasks."""
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path.rstrip("/")
        query = urllib.parse.parse_qs(parsed.query)

        try:
            # 1. DELETE /api/todos/<id>/subtasks/<subtask_id>
            match_sub = re.match(r"^/api/todos/(\d+)/subtasks/(\d+)$", path)
            if match_sub:
                todo_id = int(match_sub.group(1))
                subtask_id = int(match_sub.group(2))
                removed = self.service.remove_subtask(todo_id, subtask_id)
                self._send_json(200, {"deleted": True, "subtask": removed.to_dict()})
                return

            # 2. DELETE /api/todos/<id>
            match_todo = re.match(r"^/api/todos/(\d+)$", path)
            if match_todo:
                todo_id = int(match_todo.group(1))
                cascade = query.get("cascade", ["false"])[0].lower() in ("true", "1")
                deleted = self.service.delete_todo(todo_id, cascade=cascade)
                self._send_json(200, {"deleted": True, "todo": deleted.to_dict()})
                return

            self._send_error_json(404, f"Endpoint '{path}' not found.")

        except (TodoValidationError, ValueError) as exc:
            self._send_error_json(400, str(exc))
        except TodoNotFoundError as exc:
            self._send_error_json(404, str(exc))
        except StorageError as exc:
            self._send_error_json(500, f"Storage error: {exc}")
        except Exception as exc:  # pragma: no cover
            logger.exception("Unexpected error in DELETE %s", self.path)
            self._send_error_json(500, f"Internal server error: {exc}")


def create_server(
    host: str = "127.0.0.1",
    port: int = 8080,
    service: TodoService | None = None,
) -> ThreadingHTTPServer:
    """Create and configure a ThreadingHTTPServer instance."""
    app_service = service or TodoService()

    class BoundHandler(TodoRequestHandler):
        pass

    BoundHandler.service = app_service
    return ThreadingHTTPServer((host, port), BoundHandler)


def run_server(
    host: str = "127.0.0.1",
    port: int = 8080,
    service: TodoService | None = None,
) -> None:
    """Start the web server and serve requests until interrupted."""
    server = create_server(host=host, port=port, service=service)
    actual_port = server.server_address[1]
    url = f"http://{host}:{actual_port}"
    print(f"🚀 Todo Web Server running at: {url}")
    print("Press Ctrl+C to stop the server.")

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down web server...")
    finally:
        server.server_close()
