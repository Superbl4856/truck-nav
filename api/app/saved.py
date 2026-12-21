"""Сохранённые маршруты (точки + параметры рейса) в одном JSON-файле."""
from __future__ import annotations

import json
import os
import threading
import uuid
from datetime import datetime
from pathlib import Path

_lock = threading.Lock()


def _read(path: str) -> list[dict]:
    p = Path(path)
    if not p.is_file():
        return []
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []


def _write(path: str, items: list[dict]) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(items, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, p)


def list_routes(path: str) -> list[dict]:
    with _lock:
        return sorted(_read(path), key=lambda r: r["created"], reverse=True)


def get_route(path: str, route_id: str) -> dict | None:
    with _lock:
        return next((r for r in _read(path) if r["id"] == route_id), None)


def add_route(path: str, name: str, request: dict) -> dict:
    item = {"id": uuid.uuid4().hex[:10], "name": name.strip()[:80] or "Без названия",
            "created": datetime.now().isoformat(timespec="seconds"), "request": request}
    with _lock:
        items = _read(path)
        items.append(item)
        _write(path, items)
    return item


def delete_route(path: str, route_id: str) -> bool:
    with _lock:
        items = _read(path)
        rest = [r for r in items if r["id"] != route_id]
        if len(rest) == len(items):
            return False
        _write(path, rest)
        return True
