"""HTTP API и отдача страницы. Только стандартная библиотека Python.

Для локального прототипа: слушает 127.0.0.1, каждое обращение открывает своё соединение с SQLite.
"""
from __future__ import annotations

import json
import logging
import sqlite3
from decimal import Decimal
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from . import db, operations, reports
from .integrations.importer import import_from_file
from .validation import ValidationError

STATIC_DIR = Path(__file__).resolve().parent / "static"
STATIC_FILES = {           # белый список: никаких путей из запроса в файловую систему
    "/": ("index.html", "text/html; charset=utf-8"),
    "/static/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/static/style.css": ("style.css", "text/css; charset=utf-8"),
}
MAX_BODY = 64 * 1024
log = logging.getLogger("expim")


def make_handler(db_path, data_dir: Path = db.DATA_DIR):
    class Handler(BaseHTTPRequestHandler):
        server_version = "EXPIM-prototype"

        def log_message(self, fmt, *args):     # тише стандартного журнала
            log.info("%s %s", self.address_string(), fmt % args)

        # ---------- ответы ----------
        def _send(self, status: int, body: bytes, content_type: str) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _json(self, payload, status: int = 200) -> None:
            self._send(status, json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                       "application/json; charset=utf-8")

        def _run(self, action) -> None:
            conn = db.connect(db_path)
            try:
                self._json(action(conn))
            except ValidationError as exc:
                self._json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
            except Exception:
                log.exception("Ошибка обработки %s", self.path)
                self._json({"error": "Внутренняя ошибка сервера, подробности в консоли"},
                           HTTPStatus.INTERNAL_SERVER_ERROR)
            finally:
                conn.close()

        # ---------- защита локального сервера ----------
        def _allowed_hosts(self) -> set:
            port = self.server.server_address[1]
            return {f"127.0.0.1:{port}", f"localhost:{port}"}

        def _check_host(self) -> bool:
            """Host только свой: защита от DNS rebinding (чужой домен, указывающий на 127.0.0.1)."""
            if self.headers.get("Host") not in self._allowed_hosts():
                self._json({"error": "Недопустимый Host"}, HTTPStatus.FORBIDDEN)
                return False
            return True

        def _discard_body(self) -> None:
            """Дочитать тело перед отказом, иначе клиент получит обрыв соединения вместо ответа."""
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                length = 0
            if 0 < length <= MAX_BODY:
                self.rfile.read(length)
            self.close_connection = True

        def _check_write(self) -> bool:
            """Изменять данные можно только со своей страницы и только JSON-запросом.
            При отказе тело запроса дочитывается до ответа.
            Чужая страница не может отправить application/json без CORS-preflight, а preflight мы не разрешаем."""
            if self.headers.get("Host") not in self._allowed_hosts():
                self._discard_body()
                return self._check_host()
            origin = self.headers.get("Origin")
            if origin is not None and origin not in {f"http://{h}" for h in self._allowed_hosts()}:
                self._discard_body()
                self._json({"error": "Запрос с чужой страницы отклонён"}, HTTPStatus.FORBIDDEN)
                return False
            ctype = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
            if ctype != "application/json":
                self._discard_body()
                self._json({"error": "Нужен Content-Type: application/json"}, HTTPStatus.UNSUPPORTED_MEDIA_TYPE)
                return False
            return True

        def _body(self) -> dict:
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                raise ValidationError("Неверный Content-Length") from None
            if not 0 <= length <= MAX_BODY:
                self.close_connection = True
                raise ValidationError("Слишком большой или неверный запрос")
            try:
                data = json.loads(self.rfile.read(length) or b"{}", parse_float=Decimal)
            except (ValueError, UnicodeDecodeError):
                raise ValidationError("Тело запроса — не JSON") from None
            if not isinstance(data, dict):
                raise ValidationError("Ожидается JSON-объект")
            return data

        # ---------- маршруты ----------
        def do_GET(self):
            if not self._check_host():
                return
            url = urlparse(self.path)
            if url.path in STATIC_FILES:
                name, ctype = STATIC_FILES[url.path]
                return self._send(200, (STATIC_DIR / name).read_bytes(), ctype)
            params = {k: v[0] for k, v in parse_qs(url.query).items()}
            if url.path == "/api/meta":
                return self._run(reports.meta)
            if url.path == "/api/dashboard":
                return self._run(lambda conn: reports.dashboard(conn, params))
            self._json({"error": "Не найдено"}, HTTPStatus.NOT_FOUND)

        def do_POST(self):
            if not self._check_write():
                return
            path = urlparse(self.path).path

            def with_body(fn):
                return lambda conn: fn(conn, self._body())

            if path == "/api/receipts":
                return self._run(with_body(lambda c, b: {"id": operations.add_receipt(c, b)}))
            if path == "/api/sales":
                return self._run(with_body(lambda c, b: {"id": operations.add_sale(c, b)}))
            if path == "/api/import":
                return self._run(with_body(lambda c, b: {"runs": [
                    import_from_file(c, mp, data_dir / "mock_api" / name) for mp, name in db.MOCK_FILES.items()]}))
            if path == "/api/reset":
                def reset(c, body):
                    if body.get("confirm") is not True:
                        raise ValidationError("Сброс требует подтверждения")
                    db.reset_demo(c, data_dir)
                    return {"ok": True}
                return self._run(with_body(reset))
            self._json({"error": "Не найдено"}, HTTPStatus.NOT_FOUND)

    return Handler


def serve(db_path=db.DEFAULT_DB_PATH, host: str = "127.0.0.1", port: int = 8000) -> ThreadingHTTPServer:
    db.open_database(db_path).close()          # создать схему и демо при первом запуске
    return ThreadingHTTPServer((host, port), make_handler(db_path))
