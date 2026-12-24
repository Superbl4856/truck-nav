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


def collect_weighbridges(pbf_path: str) -> list[dict]:
    """Весы из OSM (amenity=weighbridge): точки и (по первому узлу) контуры. Часть из них частные."""
    import osmium

    found, way_node = [], {}
    fp = osmium.FileProcessor(pbf_path, osmium.osm.NODE | osmium.osm.WAY).with_filter(
        osmium.filter.TagFilter(("amenity", "weighbridge")))
    for o in fp:
        t = o.tags
        info = {"name": (t.get("name") or t.get("operator") or "")[:60],
                "private": t.get("access") in ("private", "no", "customers"),
                "itd": any(k in (t.get("operator", "") + " " + t.get("name", "")).lower()
                           for k in ("itd", "inspekcja transportu drogowego"))}
        if o.is_node():
            if o.location.valid():
                found.append({**info, "lat": round(o.location.lat, 5), "lon": round(o.location.lon, 5)})
        elif o.is_way() and len(o.nodes):
            way_node[o.id] = (o.nodes[0].ref, info)
    if way_node:
        need = {n for n, _ in way_node.values()}
        pos = {}
        for n in osmium.FileProcessor(pbf_path, osmium.osm.NODE).with_filter(osmium.filter.IdFilter(list(need))):
            if n.id in need and n.location.valid():
                pos[n.id] = (round(n.location.lat, 5), round(n.location.lon, 5))
        for nid, info in way_node.values():
            if nid in pos:
                found.append({**info, "lat": pos[nid][0], "lon": pos[nid][1]})
    return found


NON_ROAD = {"track", "path", "footway", "cycleway", "steps", "pedestrian", "bridleway", "corridor",
            "construction", "proposed", "raceway", "bus_guideway", "platform", "elevator"}


def draw_worthy(tags, r: dict) -> bool:
    """Нужна ли дорога на карте запретов: не тропа, и не частный подъезд с одним лишь acc=no."""
    hw = tags.get("highway")
    if not hw or hw in NON_ROAD:
        return False
    if hw == "service" and set(r) <= {"acc"}:
        return False
    return True


def collect_geometry(pbf_path: str, refs: dict) -> dict:
    """Второй проход: координаты только тех узлов, что нужны запретным дорогам.
    refs {way_id: [node_id...]} -> {way_id: [[lat, lon], ...]} (5 знаков после запятой)."""
    import osmium

    need = {n for lst in refs.values() for n in lst}
    pos: dict[int, tuple] = {}
    try:  # быстрый путь: нужные узлы отбирает сама библиотека (на C++), а не Python
        fp = osmium.FileProcessor(pbf_path, osmium.osm.NODE).with_filter(osmium.filter.IdFilter(list(need)))
        for n in fp:
            if n.id in need and n.location.valid():
                pos[n.id] = (round(n.location.lat, 5), round(n.location.lon, 5))
    except AttributeError:  # старая версия osmium: медленный путь
        class Nodes(osmium.SimpleHandler):
            def node(self, n):
                if n.id in need and n.location.valid():
                    pos[n.id] = (round(n.location.lat, 5), round(n.location.lon, 5))

        Nodes().apply_file(pbf_path)
    geo = {}
    for wid, lst in refs.items():
        pts = [list(pos[n]) for n in lst if n in pos]
        if len(pts) >= 2:
            geo[str(wid)] = pts
    return geo


def extract(pbf_path: str, restrictions: Optional[dict] = None, refs: Optional[dict] = None,
            **opts) -> dict:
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
                    if refs is not None and draw_worthy(tags, r):
                        refs[w.id] = [n.ref for n in w.nodes]

    Handler().apply_file(pbf_path)
    return ways


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("pbf")
    ap.add_argument("out", nargs="?", default=None)
    ap.add_argument("--restrictions", metavar="OUT",
                    help="заодно сохранить ограничения для грузовиков (hgv=no, maxweight, "
                         "maxheight...) в этот файл")
    ap.add_argument("--geometry", metavar="OUT",
                    help="сохранить геометрию запретных дорог (для показа на карте), нужен --restrictions")
    ap.add_argument("--weigh", metavar="OUT", help="сохранить весы (amenity=weighbridge) для показа на карте")
    ap.add_argument("--include-links", action="store_true",
                    help="считать платными съезды/развязки (*_link)")
    ap.add_argument("--assume-motorways-toll", action="store_true",
                    help="считать платными все motorway/S без явного toll:hgv=no")
    args = ap.parse_args()
    if args.weigh and not args.out and not args.restrictions and not args.geometry:
        # быстрый режим: только весы (один проход, без пересчёта платных и запретных дорог)
        wb = collect_weighbridges(args.pbf)
        with open(args.weigh, "w", encoding="utf-8") as f:
            json.dump(wb, f, ensure_ascii=False, separators=(",", ":"))
        print(f"Весы из OSM: {len(wb)}. Сохранено: {args.weigh}")
        return 0
    if not args.out:
        ap.error("нужен файл out")

    restr: Optional[dict] = {} if args.restrictions else None
    refs: Optional[dict] = {} if (args.geometry and args.restrictions) else None
    ways = extract(args.pbf, restrictions=restr, refs=refs, include_links=args.include_links,
                   assume_motorways=args.assume_motorways_toll)
    if args.restrictions:
        with open(args.restrictions, "w", encoding="utf-8") as f:
            json.dump({"generated_from": args.pbf, "ways": restr}, f, separators=(",", ":"))
        print(f"Дорог с ограничениями для грузовиков: {len(restr)}. Сохранено: {args.restrictions}")
    if refs is not None:
        geo = collect_geometry(args.pbf, refs)
        with open(args.geometry, "w", encoding="utf-8") as f:
            json.dump({"ways": geo}, f, separators=(",", ":"))
        print(f"Геометрия запретных дорог: {len(geo)}. Сохранено: {args.geometry}")
    if args.weigh:
        wb = collect_weighbridges(args.pbf)
        with open(args.weigh, "w", encoding="utf-8") as f:
            json.dump(wb, f, ensure_ascii=False, separators=(",", ":"))
        print(f"Весы из OSM: {len(wb)}. Сохранено: {args.weigh}")
    counts = Counter(ways.values())
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump({"generated_from": args.pbf, "counts": dict(counts), "ways": ways},
                  f, ensure_ascii=False)
    print(f"Платных для грузовиков участков (way): {len(ways)} {dict(counts)}")
    print(f"Сохранено: {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
