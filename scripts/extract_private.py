"""Платные дороги частных операторов (оранжевые): один проход по дорогам карты, без расчётов.

Запуск: python scripts/extract_private.py карта.osm.pbf data/toll_network.json
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from resolve_toll_sections import PRIVATE_RE, norm  # noqa: E402

HIGHWAYS = ("motorway", "motorway_link", "trunk", "trunk_link")


def is_private(t) -> str | None:
    """Оператор, если это платная для грузовика дорога частного оператора, иначе None."""
    if t.get("highway") not in HIGHWAYS or t.get("toll:hgv") == "no" or not (t.get("toll") == "yes" or t.get("toll:hgv") == "yes"):
        return None
    op = t.get("operator") or t.get("toll:operator") or t.get("network") or "?"
    text = norm(" ".join(filter(None, (t.get("operator"), t.get("toll:operator"), t.get("name"))))).replace("  ", " ")
    return op if PRIVATE_RE.search(text) or PRIVATE_RE.search(op) else None


def extract(pbf: str) -> dict:
    import osmium
    out = {}
    # фильтр по тегу работает внутри библиотеки: в Python попадают только платные объекты
    for o in osmium.FileProcessor(pbf, osmium.osm.WAY).with_filter(osmium.filter.KeyFilter("toll", "toll:hgv")):
        op = is_private(o.tags)
        if op:
            out[str(o.id)] = op
    return out


def main(argv=None) -> int:
    pbf, target = argv if argv is not None else sys.argv[1:]
    private = extract(pbf)
    Path(target).write_text(json.dumps({"private": private}, ensure_ascii=False), "utf-8")
    print(f"Платных дорог частных операторов (оранжевые): {len(private)} отрезков карты.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
