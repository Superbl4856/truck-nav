"""Ограничения для грузовика на дорогах (из OSM): запрет, масса, высота, ширина, длина, ось."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Optional

from .corrections import hidden, near_any
from .gpx import encode_polyline6


def load_restrictions(path: str) -> tuple[dict[int, dict], list[str]]:
    p = Path(path)
    if not p.is_file():
        return {}, [f"Файл ограничений {path} не найден — запрещённые для грузовика участки "
                    "не подсвечиваются. Запустите: docker compose run --rm extract"]
    data = json.loads(p.read_text(encoding="utf-8"))
    return {int(k): v for k, v in data.get("ways", {}).items()}, []


def check_way(r: Optional[dict], v) -> Optional[tuple[str, str, str]]:
    """(вид, причина, надпись на знаке) или None. Вид: "forbidden" — нельзя, "destination" — только до цели.
    v — модель Vehicle (weight_t, height_m, width_m, length_m, axle_load_t)."""
    if not r:
        return None
    if r.get("hgv") == "no":
        return "forbidden", "грузовикам запрещено", "✕"
    if r.get("acc") == "no":
        return "forbidden", "проезд запрещён", "✕"
    if r.get("w") is not None and v.weight_t > r["w"]:
        return "forbidden", f"ограничение массы {r['w']:g} т (у вас {v.weight_t:g} т)", f"{r['w']:g} т"
    if r.get("h") is not None and v.height_m > r["h"]:
        return "forbidden", f"ограничение высоты {r['h']:g} м (у вас {v.height_m:g} м)", f"↕{r['h']:g} м"
    if r.get("wd") is not None and v.width_m > r["wd"]:
        return "forbidden", f"ограничение ширины {r['wd']:g} м (у вас {v.width_m:g} м)", f"↔{r['wd']:g} м"
    if r.get("l") is not None and v.length_m > r["l"]:
        return "forbidden", f"ограничение длины {r['l']:g} м (у вас {v.length_m:g} м)", f"{r['l']:g} м"
    if r.get("ax") is not None and v.axle_load_t > r["ax"]:
        return "forbidden", f"ограничение нагрузки на ось {r['ax']:g} т (у вас {v.axle_load_t:g} т)", f"{r['ax']:g} т/ось"
    if r.get("hgv") in ("destination", "delivery"):
        return "destination", "только для местной доставки", "dest"
    return None


def check_edge(r: Optional[dict], coords, v, removed=()) -> Optional[tuple[str, str, str]]:
    """Как check_way, но без знаков, которые водитель убрал на этом отрезке дороги.
    Другие ограничения той же дороги остаются."""
    res = check_way(r, v)
    if not removed:
        return res
    r = dict(r or {})
    while res and hidden(coords, badge_label(res[2]), removed):
        sign = res[2]
        key = (("hgv" if r.get("hgv") == "no" else "acc") if sign == "✕" else "hgv" if sign == "dest" else
               "ax" if sign.endswith("т/ось") else "h" if sign.startswith("↕") else "wd" if sign.startswith("↔") else
               "w" if sign.endswith(" т") else "l")
        del r[key]
        res = check_way(r, v)
    return res


def restricted_sections(edges: list[dict], restrictions: dict[int, dict], v, allow=(), removed=()) -> list[dict]:
    """Подряд идущие рёбра с ограничением одного вида сливаются в участок с геометрией."""
    out: list[dict] = []
    gap = True
    for e in edges:
        res = check_edge(restrictions.get(e.get("way_id")), e.get("coords"), v, removed)
        if res and allow and near_any(e.get("coords"), allow):
            res = None  # водитель отметил: здесь можно проехать
        if not res:
            gap = True
            continue
        kind, reason, sign = res
        km = float(e.get("length", 0))
        coords = [tuple(c) for c in (e.get("coords") or [])]
        last = out[-1] if out else None
        if last and not gap and last["kind"] == kind:
            last["km"] += km
            if coords[:1] == last["_coords"][-1:]:
                coords = coords[1:]
            last["_coords"] += coords
        else:
            last = {"kind": kind, "km": km, "roads": [], "reasons": [], "sign": sign,
                    "_coords": coords}
            out.append(last)
        for n in e.get("names") or []:
            if n not in last["roads"]:
                last["roads"].append(n)
        if reason not in last["reasons"]:
            last["reasons"].append(reason)
        gap = False
    for s in out:
        pts = s.pop("_coords")
        s["shape"] = encode_polyline6(pts) if len(pts) >= 2 else None
        s["km"] = round(s["km"], 3)
    return out


# ---------- запретные дороги для показа на карте ----------

def load_geometry(path: str) -> dict[int, list]:
    p = Path(path)
    if not p.is_file():
        return {}
    data = json.loads(p.read_text(encoding="utf-8"))
    return {int(k): v for k, v in data.get("ways", {}).items()}


def badge_label(sign: str) -> str:
    """Короткая подпись для знака на карте (русские буквы есть в шрифте приложения, стрелок нет)."""
    if sign == "✕":
        return "X"
    if sign == "dest":
        return "дост"
    if sign.startswith("↕"):
        return "В" + sign[1:].replace(" м", "")
    if sign.startswith("↔"):
        return "Ш" + sign[1:].replace(" м", "")
    if sign.endswith(" т/ось"):
        return "О" + sign[:-6]
    if sign.endswith(" т"):
        return sign[:-2] + "т"
    if sign.endswith(" м"):
        return "Д" + sign[:-2]
    return sign


def _key(pt) -> tuple:
    return (round(pt[0], 5), round(pt[1], 5))


def _chains(ways: list[list]) -> list[list]:
    """Склеивает ломаные, стыкующиеся концами (по двое), в цепочки дороги."""
    ends: dict[tuple, list[int]] = {}
    for i, w in enumerate(ways):
        for pt in (w[0], w[-1]):
            ends.setdefault(_key(pt), []).append(i)
    used = [False] * len(ways)

    def partner(pt, me):
        c = [j for j in ends.get(_key(pt), []) if j != me and not used[j]]
        return c[0] if len(c) == 1 else None

    out = []
    for i, w in enumerate(ways):
        if used[i]:
            continue
        used[i] = True
        chain = list(w)
        for _ in range(2):  # вперёд, затем назад
            while True:
                j = partner(chain[-1], i)
                if j is None:
                    break
                used[j] = True
                nxt = ways[j]
                if _key(nxt[0]) != _key(chain[-1]):
                    nxt = nxt[::-1]
                chain += nxt[1:]
                i = j
            chain.reverse()
            i = -1
        out.append(chain)
    return out


def load_weigh(path: str) -> list[dict]:
    p = Path(path)
    if not p.is_file():
        return []
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return data if isinstance(data, list) else []


def restrictions_geojson(restrictions: dict[int, dict], geo: dict[int, list], v,
                         bbox: Optional[tuple] = None, weigh: Optional[list] = None) -> dict:
    """GeoJSON для карты: линии запретных дорог (красные/оранжевые) и значки в начале и конце каждой.
    bbox = (запад, юг, восток, север) в градусах; None — вся Польша."""
    groups: dict[tuple, list[list]] = {}
    for wid, r in restrictions.items():
        pts = geo.get(wid)
        if not pts:
            continue
        res = check_way(r, v)
        if not res:
            continue
        if bbox:
            w, s, e, n = bbox
            if not any(s <= p[0] <= n and w <= p[1] <= e for p in pts):
                continue
        groups.setdefault((res[0], badge_label(res[2])), []).append(pts)
    feats = []
    for (kind, label), ways in groups.items():
        for chain in _chains(ways):
            props = {"kind": kind, "label": label}
            feats.append({"type": "Feature", "properties": props, "geometry": {
                "type": "LineString", "coordinates": [[p[1], p[0]] for p in chain]}})
            for role, pt in (("start", chain[0]), ("end", chain[-1])):
                feats.append({"type": "Feature", "properties": {**props, "role": role}, "geometry": {
                    "type": "Point", "coordinates": [pt[1], pt[0]]}})
    for w in weigh or []:
        if w.get("private"):
            continue
        if bbox and not (bbox[1] <= w["lat"] <= bbox[3] and bbox[0] <= w["lon"] <= bbox[2]):
            continue
        feats.append({"type": "Feature", "properties": {
            "kind": "weigh", "label": "ITD" if w.get("itd") else "весы", "name": w.get("name", "")}, "geometry": {"type": "Point", "coordinates": [w["lon"], w["lat"]]}})
    return {"type": "FeatureCollection", "features": feats}
