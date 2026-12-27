#!/usr/bin/env python3
"""Собирает данные карты платных участков: официальные сведения ITD + геометрия из osm_matching.json.

Ничего не меняет в исходных файлах. Запуск: python official/matching/build_map.py [папка_результата] [--matching ФАЙЛ]
Пишет etoll.json (для слоя на карте) и unmatched.csv.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
OFFICIAL = HERE.parent / "itd" / "official_toll_sections.json"
SIMPLIFY_M = 5.0


def simplify(points: list, tol: float = SIMPLIFY_M) -> list:
    """Дуглас-Пекер: убирает точки, отклоняющиеся от линии меньше tol метров. Концы сохраняются."""
    if len(points) < 3:
        return points
    k = math.cos(math.radians(points[0][0])) * 111320
    xy = [(p[1] * k, p[0] * 111320) for p in points]
    keep = {0, len(points) - 1}
    stack = [(0, len(points) - 1)]
    while stack:
        a, b = stack.pop()
        ax, ay = xy[a]
        dx, dy = xy[b][0] - ax, xy[b][1] - ay
        n = dx * dx + dy * dy
        best, at = 0.0, None
        for i in range(a + 1, b):
            px, py = xy[i][0] - ax, xy[i][1] - ay
            t = max(0.0, min(1.0, (px * dx + py * dy) / n)) if n else 0.0
            d = math.hypot(px - t * dx, py - t * dy)
            if d > best:
                best, at = d, i
        if at is not None and best > tol:
            keep.add(at)
            stack += [(a, at), (at, b)]
    return [points[i] for i in sorted(keep)]


def build(official: dict, matching: dict) -> dict:
    ed = next(e for e in official["editions"] if e["edition_id"] == matching.get("official_edition_id", "2026-02-01"))
    by_id = {r["section_id"]: r for r in matching["matches"]}
    items = []
    for s in ed["sections"]:
        r = by_id.get(s["section_id"]) or {"status": "UNMATCHED", "failure_reason": "нет записи сопоставления"}
        geom = r.get("geometry")
        lines = [simplify(d["coordinates"]) for d in geom["directions"]] if geom else []
        items.append({"id": s["section_id"], "road": s["road_number"], "cat": s["road_category"], "from": s["start_point"],
                      "to": s["end_point"], "name": s["name_as_in_source"], "m": s["length_m"], "status": r["status"],
                      "confidence": r.get("confidence"), "found_m": geom["found_length_m"] if geom else None,
                      "ways": len(geom["way_ids"]) if geom else 0, "reason": (r.get("failure_reason") or "")[:600],
                      "lines": lines,
                      "points": [[p["lat"], p["lon"]] for p in (r.get("start"), r.get("end")) if p] if not geom else []})
    return {"built": datetime.now().isoformat(timespec="minutes"), "edition": ed["edition_id"],
            "osm": matching.get("osm_extract"), "sections": items}


def main(argv=None) -> int:
    p = argparse.ArgumentParser()
    p.add_argument("outdir", nargs="?", default=str(HERE.parents[1] / "data" / "etoll_map"))
    p.add_argument("--matching", default=str(HERE / "osm_matching.json"))
    p.add_argument("--official", default=str(OFFICIAL))
    a = p.parse_args(argv)
    data = build(json.loads(Path(a.official).read_text("utf-8")), json.loads(Path(a.matching).read_text("utf-8")))
    out = Path(a.outdir)
    out.mkdir(parents=True, exist_ok=True)
    (out / "etoll.json").write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), "utf-8")
    with open(out / "unmatched.csv", "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow(["section_id", "status", "road", "official_m", "from", "to", "reason"])
        for s in data["sections"]:
            if s["status"] != "MATCHED":
                w.writerow([s["id"], s["status"], s["road"], s["m"], s["from"], s["to"], s["reason"]])
    n = sum(1 for s in data["sections"] if s["lines"])
    print(f"Карта: участков {len(data['sections'])}, с линией {n}, без линии {len(data['sections']) - n}. Папка: {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
