#!/usr/bin/env python3
"""Достаёт из карты OSM список дорог, платных для грузовиков (e-TOLL).

Результат: JSON {"ways": {"<id way в OSM>": "AS" | "GPG"}}, который читает API.

Использование:
    pip install osmium
    python scripts/extract_toll_ways.py valhalla_data/poland-latest.osm.pbf data/toll_ways.json

Правила (по тегам OSM):
  * toll:hgv=yes -> платная для грузовиков; toll:hgv=no -> нет;
  * если toll:hgv нет, смотрим toll=yes;
  * категория: тег highway:class:pl (A, S -> "AS"; GP, G -> "GPG"),
    иначе по highway (motorway/trunk -> "AS", остальное -> "GPG").
Флаг --assume-motorways-toll считает платными все motorway и S-дороги без тега
toll:hgv=no (полезно, если в OSM не везде проставлены теги; возможен перерасчёт).
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from typing import Optional

ROAD_TYPES = {"motorway", "trunk", "primary", "secondary"}
LINK_TYPES = {"motorway_link", "trunk_link", "primary_link", "secondary_link"}


def classify_way(tags, include_links: bool = False,
                 assume_motorways: bool = False) -> Optional[str]:
    """Возвращает "AS", "GPG" или None (не платная для грузовиков)."""
    hw = tags.get("highway")
    if hw in LINK_TYPES:
        if not include_links:
            return None
        base = hw.replace("_link", "")
    elif hw in ROAD_TYPES:
        base = hw
    else:
        return None

    pl_class = (tags.get("highway:class:pl") or "").upper()
    if pl_class in ("A", "S"):
        category = "AS"
    elif pl_class in ("GP", "G"):
        category = "GPG"
    else:
        category = "AS" if base in ("motorway", "trunk") else "GPG"

    hgv = tags.get("toll:hgv")
    if hgv == "no":
        return None
    if hgv == "yes":
        return category
    if tags.get("toll") == "yes":
        return category
    if assume_motorways and category == "AS":
        return category
    return None


def _num(value, kind: str) -> Optional[float]:
    """Число из тега ограничения: "7.5", "7,5 t", "3.5 m", "7500 kg". Остальное -> None."""
    if not value:
        return None
    m = re.fullmatch(r"\s*(\d+(?:[.,]\d+)?)\s*(t|kg|m)?\s*", str(value).lower())
    if not m:
        return None
    x = float(m.group(1).replace(",", "."))
    if m.group(2) == "kg":
        x /= 1000.0
    if kind == "weight" and x > 100:  # "7500" без единиц — килограммы
        x /= 1000.0
    return x if x > 0 else None


RESTRICT_TAGS = {"w": ("maxweight:hgv", "maxweight", "weight"),
                 "h": ("maxheight", "height"),
                 "wd": ("maxwidth", "width"),
                 "l": ("maxlength", "length"),
                 "ax": ("maxaxleload", "axleload")}


def restriction_of(tags) -> Optional[dict]:
    """Ограничения для грузовика на дороге: {"hgv": "no"|"destination"|"delivery",
    "acc": "no", "w": т, "h": м, "wd": м, "l": м, "ax": т} или None, если ограничений нет."""
    if "highway" not in tags:
        return None
    r: dict = {}
    hgv = tags.get("hgv")
    if hgv in ("no", "destination", "delivery"):
        r["hgv"] = hgv
    elif hgv not in ("yes", "designated", "permissive"):
        for k in ("motor_vehicle", "vehicle", "access"):
            if tags.get(k) == "no":
                r["acc"] = "no"
                break
    for key, names in RESTRICT_TAGS.items():
        for name in names:
            v = _num(tags.get(name), "weight" if key in ("w", "ax") else "len")
            if v is not None:
                r[key] = v
                break
    return r or None


def extract(pbf_path: str, restrictions: Optional[dict] = None, **opts) -> dict:
    """Платные участки {way_id: категория}. Если передан словарь restrictions,
    в него же попутно собираются ограничения {way_id: restriction_of(...)}."""
    import osmium  # импорт здесь, чтобы тесты classify_way не требовали osmium

    ways: dict[str, str] = {}

    class Handler(osmium.SimpleHandler):
        def way(self, w):
            if "highway" not in w.tags:
                return
            tags = {t.k: t.v for t in w.tags}
            cat = classify_way(tags, **opts)
            if cat:
                ways[str(w.id)] = cat
            if restrictions is not None:
                r = restriction_of(tags)
                if r:
                    restrictions[str(w.id)] = r

    Handler().apply_file(pbf_path)
    return ways


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("pbf")
    ap.add_argument("out")
    ap.add_argument("--restrictions", metavar="OUT",
                    help="заодно сохранить ограничения для грузовиков (hgv=no, maxweight, "
                         "maxheight...) в этот файл")
    ap.add_argument("--include-links", action="store_true",
                    help="считать платными съезды/развязки (*_link)")
    ap.add_argument("--assume-motorways-toll", action="store_true",
                    help="считать платными все motorway/S без явного toll:hgv=no")
    args = ap.parse_args()

    restr: Optional[dict] = {} if args.restrictions else None
    ways = extract(args.pbf, restrictions=restr, include_links=args.include_links,
                   assume_motorways=args.assume_motorways_toll)
    if args.restrictions:
        with open(args.restrictions, "w", encoding="utf-8") as f:
            json.dump({"generated_from": args.pbf, "ways": restr}, f, separators=(",", ":"))
        print(f"Дорог с ограничениями для грузовиков: {len(restr)}. Сохранено: {args.restrictions}")
    counts = Counter(ways.values())
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump({"generated_from": args.pbf, "counts": dict(counts), "ways": ways},
                  f, ensure_ascii=False)
    print(f"Платных для грузовиков участков (way): {len(ways)} {dict(counts)}")
    print(f"Сохранено: {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
