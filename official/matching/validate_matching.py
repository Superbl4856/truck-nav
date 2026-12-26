#!/usr/bin/env python3
"""Независимый валидатор osm_matching.json: JSON Schema и ссылочная целостность с официальной базой ITD.

Только чтение исходных файлов; пишет reports/validation_report.md. Код сопоставителя не импортирует.
Запуск: python official/matching/validate_matching.py [папка_с_osm_matching.json] [--official ФАЙЛ]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
LEN_TOL = 0.10
MAX_STEP_M = 3000.0
BBOX = (48.9, 55.0, 13.9, 24.3)  # Польша с небольшим запасом: lat_min, lat_max, lon_min, lon_max
OFFICIAL_ONLY = {"length_m", "name_as_in_source", "road_number", "road_category", "start_point", "end_point"}


def dist(a, b) -> float:
    k = math.cos(math.radians((a[0] + b[0]) / 2))
    return math.hypot((a[0] - b[0]) * 111320, (a[1] - b[1]) * 111320 * k)


def validate(matching: dict, official: dict, schema: dict) -> list[tuple[str, list[str]]]:
    """Возвращает список (название проверки, ошибки)."""
    from jsonschema import Draft202012Validator
    checks: list[tuple[str, list[str]]] = []

    def add(name, errs):
        checks.append((name, list(errs)))

    add("JSON Schema", [f"{'/'.join(map(str, e.absolute_path))}: {e.message[:200]}"
                        for e in Draft202012Validator(schema).iter_errors(matching)])
    ed = next((e for e in official["editions"] if e["edition_id"] == matching.get("official_edition_id", "2026-02-01")), None)
    if ed is None:
        add("Редакция ITD найдена", ["редакции нет в официальной базе"])
        return checks
    secs = ed["sections"]
    recs = matching.get("matches", [])
    ids, rids = [s["section_id"] for s in secs], [r.get("section_id") for r in recs]
    add("Ровно 1037 записей", [] if len(recs) == 1037 == len(secs) else [f"записей {len(recs)}, участков {len(secs)}"])
    add("section_id уникальны", [k for k, n in Counter(rids).items() if n > 1][:20])
    add("Связь с официальными участками: все section_id, в том же порядке",
        [] if ids == rids else [f"нет: {sorted(set(ids) - set(rids))[:5]}, лишние: {sorted(set(map(str, rids)) - set(ids))[:5]}"])
    add("edition_id записей", [r["section_id"] for r in recs if r.get("edition_id") != ed["edition_id"]][:20])
    add("Официальные поля не скопированы в сопоставление", [r["section_id"] for r in recs if OFFICIAL_ONLY & set(r)][:20])
    canon = hashlib.sha256(json.dumps(secs, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()
    add("Официальная база не изменена (content_sha256)",
        [] if canon == ed["verification"]["content_sha256"] == matching.get("official_content_sha256", canon)
        else ["хэш участков ITD не совпадает с записанным"])

    by_id = {s["section_id"]: s for s in secs}
    extract = matching.get("osm_extract")
    if extract is None:
        add("Сопоставление ещё не выполнялось: все записи UNMATCHED",
            [r["section_id"] for r in recs if r.get("status") != "UNMATCHED" or r.get("geometry")][:20])
        return checks
    bad: dict[str, list[str]] = {k: [] for k in ("src", "unm", "mat", "geo", "bbox", "step", "ends", "reason")}
    for r in recs:
        sid, st, geom = r.get("section_id"), r.get("status"), r.get("geometry")
        s = by_id.get(sid)
        if s is None:
            continue
        if (r.get("source") or {}).get("sha256") != extract["sha256"] or not (r.get("source") or {}).get("obtained"):
            bad["src"].append(sid)
        if st == "UNMATCHED" and geom is not None:
            bad["unm"].append(sid)
        if st != "MATCHED" and not r.get("failure_reason"):
            bad["reason"].append(sid)
        if st == "MATCHED":
            d = (geom or {}).get("directions", [])
            if (sorted(x["direction"] for x in d) != ["A->B", "B->A"] or not r.get("start") or not r.get("end")
                    or r.get("confidence") not in ("high", "medium") or r.get("alternatives")
                    or any(abs(x["found_length_m"] - s["length_m"]) / s["length_m"] > LEN_TOL for x in d)):
                bad["mat"].append(sid)
        if geom:
            dirs = geom.get("directions", [])
            if not dirs or set(geom["way_ids"]) != {w for x in dirs for w in x["way_ids"]}:
                bad["geo"].append(sid)
            for x in dirs:
                c = x["coordinates"]
                if any(not (BBOX[0] <= p[0] <= BBOX[1] and BBOX[2] <= p[1] <= BBOX[3]) for p in c):
                    bad["bbox"].append(sid)
                length = 0.0
                for p, q in zip(c, c[1:]):
                    step = dist(p, q)
                    length += step
                    if step > MAX_STEP_M:
                        bad["step"].append(sid)
                if abs(length - x["found_length_m"]) > max(20, 0.02 * length):
                    bad["geo"].append(sid)
                if r.get("start") and r.get("end") and c:
                    a, b = (r["start"], r["end"]) if x["direction"] == "A->B" else (r["end"], r["start"])
                    if dist(c[0], (a["lat"], a["lon"])) > 450 or dist(c[-1], (b["lat"], b["lon"])) > 450:
                        bad["ends"].append(sid)
    for key, name in (("src", "Источник, дата получения и хэш выгрузки у каждой записи"),
                      ("unm", "UNMATCHED без геометрии"), ("reason", "У всех не-MATCHED есть обоснование"),
                      ("mat", "MATCHED: два направления, длина ±10%, точки, confidence"),
                      ("geo", "Геометрия согласована с way_ids и длиной"), ("bbox", "Координаты в пределах Польши"),
                      ("step", "Геометрия непрерывна (без скачков)"), ("ends", "Геометрия начинается и кончается у своих точек")):
        add(name, sorted(set(bad[key]))[:20])
    return checks


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="Валидатор сопоставления e-TOLL с OSM")
    p.add_argument("folder", nargs="?", default=str(HERE))
    p.add_argument("--official", default=str(HERE.parent / "itd" / "official_toll_sections.json"))
    a = p.parse_args(argv)
    folder = Path(a.folder)
    matching = json.loads((folder / "osm_matching.json").read_text("utf-8"))
    official = json.loads(Path(a.official).read_text("utf-8"))
    schema = json.loads((HERE / "osm_matching.schema.json").read_text("utf-8"))
    checks = validate(matching, official, schema)
    L = ["# Проверка osm_matching.json", ""]
    for name, errs in checks:
        L.append(f"- [{'OK' if not errs else 'ERROR'}] {name}" + (f": {errs[:10]}" if errs else ""))
    ok = not any(e for _, e in checks)
    L += ["", "Статусы: " + ", ".join(f"{k} {v}" for k, v in sorted(Counter(r.get("status") for r in matching["matches"]).items())),
          "", f"Итог: **{'PASS' if ok else 'FAIL'}**",
          "", "Проверяется целостность и внутренняя согласованность. Правильность выбора дороги на местности это не доказывает."]
    (folder / "reports").mkdir(exist_ok=True)
    (folder / "reports" / "validation_report.md").write_text("\n".join(L) + "\n", encoding="utf-8")
    print("\n".join(L))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
