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


def extract(pbf_path: str, **opts) -> dict:
    import osmium  # импорт здесь, чтобы тесты classify_way не требовали osmium

    ways: dict[str, str] = {}

    class Handler(osmium.SimpleHandler):
        def way(self, w):
            if "highway" not in w.tags:
                return
            cat = classify_way({t.k: t.v for t in w.tags}, **opts)
            if cat:
                ways[str(w.id)] = cat

    Handler().apply_file(pbf_path)
    return ways


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("pbf")
    ap.add_argument("out")
    ap.add_argument("--include-links", action="store_true",
                    help="считать платными съезды/развязки (*_link)")
    ap.add_argument("--assume-motorways-toll", action="store_true",
                    help="считать платными все motorway/S без явного toll:hgv=no")
    args = ap.parse_args()

    ways = extract(args.pbf, include_links=args.include_links,
                   assume_motorways=args.assume_motorways_toll)
    counts = Counter(ways.values())
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump({"generated_from": args.pbf, "counts": dict(counts), "ways": ways},
                  f, ensure_ascii=False)
    print(f"Платных для грузовиков участков (way): {len(ways)} {dict(counts)}")
    print(f"Сохранено: {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
