"""Ручные отметки водителя: «здесь нельзя проехать» (знак) и «здесь можно проехать».

Хранятся в одном JSON-файле. Каждая отметка: id, lat, lon, kind (deny|allow),
sign (height|weight|width|length|axle|other), value (число со знака), note,
updated (мс, для слияния с телефоном), deleted (метка удаления)."""
from __future__ import annotations

import json
import math
import os
import threading
import time
from pathlib import Path
from typing import Optional

_lock = threading.Lock()

SIGNS = ("height", "weight", "width", "length", "axle", "other")
SIGN_RU = {"height": "высота", "weight": "масса", "width": "ширина",
           "length": "длина", "axle": "нагрузка на ось", "other": "знак"}
SIGN_UNIT = {"height": "м", "weight": "т", "width": "м", "length": "м", "axle": "т", "other": ""}
MAX_EXCLUDE = 45  # у Valhalla по умолчанию не больше 50 исключаемых точек
_VEHICLE_ATTR = {"height": "height_m", "weight": "weight_t", "width": "width_m",
                 "length": "length_m", "axle": "axle_load_t"}


def load(path: Optional[str]) -> list[dict]:
    if not path:
        return []
    p = Path(path)
    if not p.is_file():
        return []
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return data if isinstance(data, list) else []


def _save(path: str, items: list[dict]) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(items, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, p)


def clean(item: dict) -> Optional[dict]:
    """Проверка и нормализация одной отметки; None, если она негодная."""
    try:
        cid = str(item["id"])[:40]
        lat, lon = float(item["lat"]), float(item["lon"])
        kind = item.get("kind")
        sign = item.get("sign") or "other"
        if not cid or kind not in ("deny", "allow", "watch", "hide") or sign not in SIGNS:
            return None
        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
            return None
        value = item.get("value")
        value = float(value) if value not in (None, "") else None
        if value is not None and not (0 < value <= 100):
            value = None
        out = {"id": cid, "lat": round(lat, 6), "lon": round(lon, 6), "kind": kind,
               "sign": sign, "value": value, "note": str(item.get("note") or "")[:100],
               "updated": int(item.get("updated") or time.time() * 1000),
               "deleted": bool(item.get("deleted"))}
        if kind == "hide":  # водитель убрал знак из карты: что за знак и по какой линии
            label = str(item.get("label") or "")[:12]
            path = item.get("path")
            if not label or not isinstance(path, list) or not path:
                return None
            out["label"] = label
            out["path"] = [[round(float(p[0]), 6), round(float(p[1]), 6)] for p in path[:2000]]
            return out
        if item.get("lat2") is not None and item.get("lon2") is not None:  # участок дороги из двух точек
            lat2, lon2 = float(item["lat2"]), float(item["lon2"])
            if -90 <= lat2 <= 90 and -180 <= lon2 <= 180:
                out["lat2"], out["lon2"] = round(lat2, 6), round(lon2, 6)
                for key, cap in (("path", 400), ("mids", 60)):
                    pts = item.get(key)
                    if isinstance(pts, list):
                        out[key] = [[round(float(p[0]), 6), round(float(p[1]), 6)] for p in pts[:cap]]
        return out
    except (KeyError, TypeError, ValueError):
        return None


def merge(path: str, incoming: list[dict]) -> list[dict]:
    """Слить присланные отметки с файлом: по id побеждает более новая. Вернуть всё (с удалёнными)."""
    with _lock:
        have = {c["id"]: c for c in load(path)}
        for raw in incoming:
            c = clean(raw)
            if c and (c["id"] not in have or c["updated"] > have[c["id"]]["updated"]
                      or (c["updated"] == have[c["id"]]["updated"] and "path" in c
                          and "path" not in have[c["id"]])):
                have[c["id"]] = c
        items = sorted(have.values(), key=lambda c: c["updated"])
        _save(path, items)
        return items


def remove(path: str, cid: str) -> bool:
    with _lock:
        items = load(path)
        hit = next((c for c in items if c.get("id") == cid and not c.get("deleted")), None)
        if not hit:
            return False
        hit["deleted"] = True
        hit["updated"] = int(time.time() * 1000)
        _save(path, items)
        return True


def active(items: list[dict]) -> list[dict]:
    return [c for c in items if not c.get("deleted")]


def denies(items: list[dict], v) -> list[tuple[float, float]]:
    """Точки «нельзя», которые касаются ЭТОГО грузовика: знак с числом действует, только если
    груз больше числа; знак без числа («другое») действует всегда."""
    out = []
    for c in active(items):
        if c["kind"] != "deny":
            continue
        attr, val = _VEHICLE_ATTR.get(c["sign"]), c.get("value")
        if attr and val is not None and not getattr(v, attr) > val:
            continue
        if c.get("lat2") is not None:  # участок: исключаем все рёбра дороги между точками
            out += [tuple(m) for m in (c.get("mids") or [(c["lat"], c["lon"]), (c["lat2"], c["lon2"])])]
        else:
            out.append((c["lat"], c["lon"]))
    return out[:MAX_EXCLUDE]


def allows(items: list[dict]) -> list[tuple[float, float]]:
    return [(c["lat"], c["lon"]) for c in active(items) if c["kind"] == "allow"]


def hides(items: list[dict]) -> list[dict]:
    """Знаки из карты, которые водитель убрал (или заменил своими)."""
    return [c for c in active(items) if c["kind"] == "hide" and c.get("path")]


def _off_path_m(p, path) -> float:
    """Расстояние от точки до ломаной, м."""
    k = 111_195 * math.cos(math.radians(p[0]))
    best = _dist_m(p, path[0])
    for a, b in zip(path, path[1:]):
        ax, ay = (a[1] - p[1]) * k, (a[0] - p[0]) * 111_195
        dx, dy = (b[1] - a[1]) * k, (b[0] - a[0]) * 111_195
        n = dx * dx + dy * dy
        t = max(0.0, min(1.0, -(ax * dx + ay * dy) / n)) if n else 0.0
        best = min(best, math.hypot(ax + t * dx, ay + t * dy))
    return best


def hidden(coords, label: str, removed: list[dict]) -> bool:
    """Весь отрезок дороги лежит на убранном знаке того же вида."""
    return bool(coords) and any(
        h["label"] == label and all(_off_path_m(p, h["path"]) <= 15 for p in coords) for h in removed)


def _dist_m(a, b) -> float:
    la = math.radians((a[0] + b[0]) / 2)
    dy = (a[0] - b[0]) * 111_195
    dx = (a[1] - b[1]) * 111_195 * math.cos(la)
    return math.hypot(dx, dy)


def near_any(coords, points, radius_m: float = 40) -> bool:
    """Есть ли у ломаной (список [lat, lon]) вершина или середина звена рядом с одной из точек."""
    if not points or not coords:
        return False
    pts = [tuple(c) for c in coords]
    if len(pts) > 1:
        pts += [((a[0] + b[0]) / 2, (a[1] + b[1]) / 2) for a, b in zip(pts, pts[1:])]
    return any(_dist_m(c, p) <= radius_m for c in pts for p in points)


def nearest_vertex(coords, point) -> float:
    return min((_dist_m(tuple(c), point) for c in coords), default=float("inf"))


async def fill_paths(items: list[dict], valhalla) -> None:
    """Для отметок-участков считаем дорогу между точками: path (рисуем) и mids (исключаем из маршрутов)."""
    from .gpx import decode_polyline6
    for c in items:
        if c.get("lat2") is None or c.get("deleted") or c.get("path"):
            continue
        a, b = (c["lat"], c["lon"]), (c["lat2"], c["lon2"])
        try:
            trip = await valhalla.route([{"lat": a[0], "lon": a[1]}, {"lat": b[0], "lon": b[1]}], {}, "ru",
                                        costing="auto")
            shape = trip["legs"][0]["shape"]
            edges = await valhalla.trace_edges(shape, {}, costing="auto")
            c["path"] = [list(p) for p in decode_polyline6(shape)][:400]
            mids = []
            for e in edges:
                co = e.get("coords") or []
                if co:
                    mids.append(list(co[len(co) // 2]))
            c["mids"] = mids[:60] or [list(a), list(b)]
        except Exception:  # не мешаем синхронизации
            c["path"] = [list(a), list(b)]
            c["mids"] = [list(a), [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2], list(b)]


def describe(c: dict) -> str:
    if c["kind"] == "hide":
        return f"убран знак из карты: {c.get('label', '')}"
    if c["kind"] == "watch":
        return "контроль ITD" + (f" ({c['note']})" if c.get("note") else "")
    if c["kind"] == "allow":
        return "можно проехать" + (f" ({c['note']})" if c.get("note") else "")
    name = SIGN_RU.get(c["sign"], "знак")
    val = f" {c['value']:g} {SIGN_UNIT[c['sign']]}".rstrip() if c.get("value") is not None else ""
    return f"нельзя: {name}{val}" + (f" ({c['note']})" if c.get("note") else "")
