"""Запуск прототипа: python run.py  ->  http://127.0.0.1:8000

  --port 8001      другой порт
  --reset          вернуть исходные данные задания (атомарно: при ошибке БД не меняется)
  --no-browser     не открывать браузер
"""
import argparse
import logging
import sys
import webbrowser
from pathlib import Path

from app import db
from app.server import serve
from app.validation import ValidationError


def main() -> None:
    if sys.version_info < (3, 9):
        sys.exit("Нужен Python 3.9 или новее")
    parser = argparse.ArgumentParser(description="EXPIM — прототип управленческой аналитики")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--db", type=Path, default=db.DEFAULT_DB_PATH)
    parser.add_argument("--reset", action="store_true")
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()

    logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(levelname)s %(message)s")
    try:
        db.prepare_database(args.db, reset=args.reset)
    except ValidationError as exc:
        sys.exit(f"Не удалось подготовить БД: {exc}\nФайл БД не изменён.")
    server = serve(args.db, port=args.port)
    url = f"http://127.0.0.1:{args.port}"
    print(f"EXPIM запущен: {url}  (БД: {args.db})\nОстановить: Ctrl+C")
    if not args.no_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nОстановлено")


if __name__ == "__main__":
    main()
