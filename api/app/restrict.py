"""Ограничения для грузовика на дорогах (из OSM): запрет, масса, высота, ширина, длина, ось."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Optional

from .corrections import near_any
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


def restricted_sections(edges: list[dict], restrictions: dict[int, dict], v, allow=()) -> list[dict]:
    """Подряд идущие рёбра с ограничением одного вида сливаются в участок с геометрией."""
    out: list[dict] = []
    gap = True
    for e in edges:
        res = check_way(restrictions.get(e.get("way_id")), v)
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
