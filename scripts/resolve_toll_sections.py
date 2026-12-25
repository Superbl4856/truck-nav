#!/usr/bin/env python3
"""Находит в карте OSM платные участки из официального списка e-TOLL (новые с 1 февраля 2026).

Список (scripts/toll_sections.json) взят у Минфина: дорога, начало, конец, длина в метрах.
Для каждой цепочки участков скрипт:
  1. находит начало и конец на карте (узел «Węzeł …», перекрёсток с дорогой по номеру или населённый пункт);
  2. строит кратчайший путь по дороге с этим номером (в обе стороны);
  3. сравнивает найденную длину с официальной и записывает дороги, только если длина сошлась.
То, что не нашлось или не сошлось по длине, попадает в отчёт: такие участки не красятся.

Запуск (в Docker, см. docker-compose.yml, сервис extract-sections):
    python scripts/resolve_toll_sections.py valhalla_data/poland-latest.osm.pbf \
        scripts/toll_sections.json data/toll_network.json
"""
from __future__ import annotations

import argparse
import heapq
import json
import math
import re
import sys
import unicodedata
from collections import defaultdict

PLACES = {"city", "town", "village", "hamlet", "suburb", "locality", "neighbourhood", "quarter", "isolated_dwelling"}
POOL_HW = {"motorway", "motorway_link", "trunk", "trunk_link", "primary_link", "secondary_link"}
POOL_HW = {"motorway", "motorway_link", "trunk", "trunk_link", "primary_link", "secondary_link"}
# платные дороги с частным оператором: плата не через e-TOLL, а на шлагбаумах оператора
PRIVATE_RE = re.compile(r"gdansk transport|\bgtc\b|autostrada wielkopolska|stalexport|autostrada eksploatacja|amberone|"
                        r"autostrada slaska|katowice.krakow|concession|koncesj", re.I)
ROAD_HW = {"motorway", "motorway_link", "trunk", "trunk_link", "primary", "primary_link", "secondary", "secondary_link"}


def norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", (s or "").casefold().replace("ł", "l"))
    s = "".join(c for c in s if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


ABBR = [(r"\btryb\b", ["trybunalski"]), (r"\bmaz\b", ["mazowiecki", "mazowiecka", "mazowieckie"]),
        (r"\bwlkp\b", ["wielkopolski", "wielkopolska", "wielkopolskie"]), (r"\bsl\b", ["slaski", "slaska"]),
        (r"\bgor\b", ["gorny", "gorna", "gorne"]), (r"\bdol\b", ["dolny", "dolna", "dolne"]),
        (r"\bpn\b", ["polnoc"]), (r"\bpd\b", ["poludnie"]), (r"\bzach\b", ["zachod"]), (r"\bwsch\b", ["wschod"])]


def variants(name: str) -> list[str]:
    """Названия в списке сокращены («Tryb.», «Maz.»), в OSM они полные: пробуем оба написания."""
    base = norm(name)
    out = [base]
    for pat, subs in ABBR:
        nxt = []
        for v in out:
            if re.search(pat, v):
                nxt += [re.sub(pat, sub, v) for sub in subs]
        out += nxt
    return list(dict.fromkeys(out))


def dist_m(a, b) -> float:
    la1, lo1, la2, lo2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 12742000 * math.asin(math.sqrt(h))


# ---------- разбор текста начала/конца ----------
CROSS_RE = re.compile(r"(?:skrzyżowanie|połączenie)\s+(?:z\s+)?drogą\s+(?:\w+\s+)?(?:nr\s+)?(\d+[A-Za-z]?)", re.I)


def parse_anchor(text: str) -> list[tuple[str, str]]:
    """Варианты привязки по убыванию надёжности: [('junction', имя), ('cross', номер), ('place', имя)]."""
    out: list[tuple[str, str]] = []
    t = text.strip()
    place = re.split(r"[,(]", t)[0].strip()
    place = re.sub(r"^(Węzeł|granica m\.|Blok)\s+", "", place, flags=re.I)
    place = re.sub(r"\s+(Rondo|Obwodnica\s*\d*)$", "", place, flags=re.I).strip()
    if re.match(r"^Węzeł\s+", t, re.I):
        out.append(("junction", place))
    m = CROSS_RE.search(t)
    if m:
        out.append(("cross", m.group(1).upper()))
    if place:
        out.append(("place", place))
    return out


def build_runs(sections: list[dict]) -> list[dict]:
    """Склеивает идущие подряд участки одной дороги (конец одного = начало другого) в цепочки."""
    by_road: dict[str, list[dict]] = defaultdict(list)
    for s in sections:
        by_road[s["road"]].append(s)
    runs = []
    for road, secs in by_road.items():
        starts: dict[str, list[dict]] = defaultdict(list)
        for s in secs:
            starts[norm(s["from"])].append(s)
        ends = {norm(s["to"]) for s in secs}
        used: set[int] = set()
        heads = [s for s in secs if norm(s["from"]) not in ends] + secs  # остатки (циклы) в конце
        for h in heads:
            if id(h) in used:
                continue
            chain, cur = [h], h
            used.add(id(h))
            while True:
                nxt = next((x for x in starts.get(norm(cur["to"]), []) if id(x) not in used), None)
                if not nxt:
                    break
                used.add(id(nxt))
                chain.append(nxt)
                cur = nxt
            runs.append({"road": road, "from": chain[0]["from"], "to": chain[-1]["to"],
                         "m": sum(x["m"] for x in chain), "parts": len(chain), "secs": chain})
    return runs


# ---------- чтение карты ----------
def _oneway(t, hw: str) -> int:
    ow = t.get("oneway")
    return -1 if ow == "-1" else 1 if ow in ("yes", "1", "true") or (
        ow is None and (hw.startswith("motorway") or t.get("junction") == "roundabout")) else 0


def road_token(road: str) -> tuple[str, bool]:
    """('S5', False) для S5/A2; ('50', True) для DK50."""
    if road.startswith("DK"):
        return road[2:], True
    return road, False


def read_osm(pbf: str, runs: list[dict]) -> dict:
    import osmium

    main = {}  # номер на карте -> {'dk': bool, 'ways': []}
    cross_refs: set[str] = set()
    place_names: set[str] = set()
    for r in runs:
        tok, dk = road_token(r["road"])
        main[tok] = {"dk": dk, "ways": []}
        # берём названия у ВСЕХ участков цепочки: если цепочка не сошлась целиком,
        # каждый участок решается отдельно и ему нужны промежуточные развязки
        for sec in [r] + list(r.get("secs", [])):
            for key in ("from", "to"):
                for kind, val in parse_anchor(sec[key]):
                    if kind == "cross":
                        cross_refs.add(val)
                    elif kind in ("place", "junction"):
                        place_names.update(variants(val))
    cross_nodes: dict[str, set[int]] = defaultdict(set)
    junctions: dict[str, list[tuple[int, float, float]]] = defaultdict(list)
    places: dict[str, list[tuple[float, float]]] = defaultdict(list)
    junction_all: set[str] = set()

    # Проход 0: маршруты-отношения (route=road, ref=S7). В них входят и куски дороги без собственного тега ref
    rel_tokens: dict[int, set[str]] = defaultdict(set)
    for o in osmium.FileProcessor(pbf, osmium.osm.RELATION).with_filter(osmium.filter.KeyFilter("route")):
        t = o.tags
        if t.get("route") != "road":
            continue
        wanted = [x.strip() for x in (t.get("ref") or "").split(";") if x.strip() in main or x.strip() in cross_refs]
        if not wanted:
            continue
        for m in o.members:
            if m.type == "w":
                rel_tokens[m.ref].update(wanted)

    # Проход 1: только дороги (без координат, быстро и без большой памяти)
    raw_ways: list[tuple[str, dict]] = []
    private: dict[int, str] = {}  # платные дороги частных операторов (не e-TOLL): way -> оператор
    tag_ops: dict[int, str] = {}  # все платные по тегам motorway/trunk: way -> оператор (для диагностики)
    pool_ways: list[dict] = []  # съезды и дороги без нужного номера: нужны, чтобы пройти развязку, где номер «рвётся»
    max_way = 0
    for o in osmium.FileProcessor(pbf, osmium.osm.WAY).with_filter(osmium.filter.KeyFilter("highway")):
        t = o.tags
        max_way = max(max_way, o.id)
        hw, ref = t.get("highway"), t.get("ref")
        if hw in ("motorway", "motorway_link", "trunk", "trunk_link") and t.get("toll:hgv") != "no" \
                and (t.get("toll") == "yes" or t.get("toll:hgv") == "yes"):
            op = t.get("operator") or t.get("toll:operator") or t.get("network") or "?"
            tag_ops[o.id] = op
            if PRIVATE_RE.search(norm(" ".join(filter(None, (t.get("operator"), t.get("toll:operator"), t.get("name")))))
                                 .replace("  ", " ")) or PRIVATE_RE.search(op):
                private[o.id] = op
        if hw not in ROAD_HW:
            continue
        toks = [x.strip() for x in ref.split(";")] if ref else []
        toks += [x for x in rel_tokens.get(o.id, ()) if x not in toks]
        if not any(tok in main or tok in cross_refs for tok in toks):
            if hw in POOL_HW:
                pids = [n.ref for n in o.nodes]
                if len(pids) >= 2:
                    pool_ways.append({"id": o.id, "ids": pids, "oneway": _oneway(t, hw), "hw": hw})
            continue
        ids = [n.ref for n in o.nodes]
        if len(ids) < 2:
            continue
        for tok in toks:
            if tok in cross_refs:
                cross_nodes[tok].update(ids)
        oneway = _oneway(t, hw)
        for tok in toks:
            if tok in main:
                raw_ways.append((tok, {"id": o.id, "ids": ids, "oneway": oneway, "hw": hw}))

    # Проход 2: узлы с названиями (развязки и населённые пункты)
    for o in osmium.FileProcessor(pbf, osmium.osm.NODE).with_filter(osmium.filter.KeyFilter("highway", "place")):
        if not o.location.valid():
            continue
        t = o.tags
        nm = norm(t.get("name", ""))
        if nm.startswith("wezel "):
            nm = nm[6:]
        if t.get("highway") == "motorway_junction" and nm:
            junction_all.add(nm)
        if nm not in place_names:
            continue
        if t.get("highway") == "motorway_junction":
            junctions[nm].append((o.id, o.location.lat, o.location.lon))
        elif t.get("place") in PLACES:
            places[nm].append((o.location.lat, o.location.lon))

    # Проход 3: координаты только тех узлов, из которых состоят нужные дороги
    need = {n for _, w in raw_ways for n in w["ids"]} | {n for w in pool_ways for n in w["ids"]}
    coord: dict[int, tuple[float, float]] = {}
    for o in osmium.FileProcessor(pbf, osmium.osm.NODE).with_filter(osmium.filter.IdFilter(list(need))):
        if o.location.valid():
            coord[o.id] = (o.location.lat, o.location.lon)
    for tok, w in raw_ways:
        nodes = [(i, *coord[i]) for i in w["ids"] if i in coord]
        if len(nodes) >= 2:
            main[tok]["ways"].append({"id": w["id"], "nodes": nodes, "oneway": w["oneway"], "hw": w["hw"]})
    pool = []
    for w in pool_ways:
        nodes = [(i, *coord[i]) for i in w["ids"] if i in coord]
        if len(nodes) >= 2:
            pool.append({"id": w["id"], "nodes": nodes, "oneway": w["oneway"], "hw": w["hw"]})
    return {"pool": pool, "main": main, "cross": cross_nodes, "junctions": junctions, "places": places,
            "junction_all": sorted(junction_all), "max_way_id": max_way,
            "private": private, "tag_ops": tag_ops}


def build_graph(ways: list[dict]):
    adj: dict[int, list[tuple[int, float, int]]] = defaultdict(list)
    pos: dict[int, tuple[float, float]] = {}
    for w in ways:
        pts = w["nodes"]
        for (a, la, lo), (b, lb, lc) in zip(pts, pts[1:]):
            pos[a], pos[b] = (la, lo), (lb, lc)
            d = dist_m((la, lo), (lb, lc))
            if w["oneway"] >= 0:
                adj[a].append((b, d, w["id"]))
            if w["oneway"] <= 0:
                adj[b].append((a, d, w["id"]))
    return adj, pos


def nearest(pos: dict, point, limit_m: float) -> int | None:
    best, bid = limit_m, None
    dlat = limit_m / 111000.0
    for nid, p in pos.items():
        if abs(p[0] - point[0]) > dlat:
            continue
        d = dist_m(p, point)
        if d < best:
            best, bid = d, nid
    return bid


def candidates(kind: str, val: str, osm: dict, pos: dict) -> set[int]:
    out: set[int] = set()
    if kind == "junction":
        for v in variants(val):
            for nid, la, lo in osm["junctions"].get(v, []):
                n = nid if nid in pos else nearest(pos, (la, lo), 1500)
                if n is not None:
                    out.add(n)
        return out
    if kind == "cross":
        return {n for n in osm["cross"].get(val, set()) if n in pos}
    for v in variants(val):
        for pt in osm["places"].get(v, []):
            n = nearest(pos, pt, 3000)
            if n is not None:
                out.add(n)
    if not out:  # «граница города»: центр города может быть дальше от дороги; длина всё равно проверяется
        for v in variants(val):
            for pt in osm["places"].get(v, []):
                n = nearest(pos, pt, 9000)
                if n is not None:
                    out.add(n)
    return out


def explain(text: str, osm: dict, pos: dict) -> str:
    """Почему конец участка не нашёлся: сколько вариантов на карте и какие похожие названия есть."""
    import difflib
    parts = []
    for kind, val in parse_anchor(text):
        n = len(candidates(kind, val, osm, pos))
        s = f"{kind} «{val}»: {n}"
        if n == 0 and kind == "junction":
            cl = difflib.get_close_matches(norm(val), osm["junction_all"], n=3, cutoff=0.6)
            s += " (похожие развязки: " + (", ".join(cl) if cl else "нет") + ")"
        parts.append(s)
    return "; ".join(parts)


def shortest(adj, sources: set[int], targets: set[int]):
    heap = [(0.0, s, None) for s in sources]
    heapq.heapify(heap)
    best = {s: 0.0 for s in sources}
    prev: dict[int, tuple[int, int]] = {}
    while heap:
        d, u, _ = heapq.heappop(heap)
        if d > best.get(u, 1e18):
            continue
        if u in targets:
            ways, cur = [], u
            while cur in prev:
                cur, w = prev[cur][0], prev[cur][1]
                ways.append(w)
            return d, set(ways)
        for v, w, wid in adj.get(u, ()):
            nd = d + w
            if nd < best.get(v, 1e18):
                best[v] = nd
                prev[v] = (u, wid)
                heapq.heappush(heap, (nd, v, None))
    return None


def tolerance(m: float, kinds: tuple[str, str], parts: int = 1) -> float:
    if "place" in kinds:
        return max(0.15 * m, 2500.0)
    if kinds == ("junction", "junction") and parts == 1:  # у цепочки допуск строгий, иначе путь срезает; официальная длина считается между осями развязок, на карте узлы стоят иначе
        return max(0.30 * m, 1200.0)
    return max(0.10 * m, 700.0)


def extend_with_pool(ways: list[dict], pool: list[dict], hops: int = 2) -> list[dict]:
    """Съезды и дороги без нужного номера, которые цепляются за дорогу (до нескольких шагов от неё)."""
    have = {n for w in ways for n, _, _ in w["nodes"]}
    taken: list[dict] = []
    left = pool
    for _ in range(hops):
        nxt, grew = [], False
        for w in left:
            if any(n in have for n, _, _ in w["nodes"]):
                taken.append(w)
                have.update(n for n, _, _ in w["nodes"])
                grew = True
            else:
                nxt.append(w)
        left = nxt
        if not grew:
            break
    return taken


def resolve_run(run: dict, osm: dict) -> dict:
    tok, dk = road_token(run["road"])
    ways = osm["main"][tok]["ways"]
    unchecked = run.get("m") is None
    res = {"road": run["road"], "from": run["from"], "to": run["to"], "official_m": run["m"], "unchecked": unchecked,
           "parts": run["parts"], "status": "нет", "found_m": None, "ways": set(), "note": ""}
    if not ways:
        res["note"] = f"на карте нет дороги с номером {tok}"
        return res
    if "graph" not in osm["main"][tok]:
        osm["main"][tok]["graph"] = build_graph(ways)
    adj, pos = osm["main"][tok]["graph"]
    cat_ways: set[int] = set()

    def solve(adj, pos):
        results = []
        for direction in ("forward", "back"):
            a_txt, b_txt = (run["from"], run["to"]) if direction == "forward" else (run["to"], run["from"])
            best = None
            for ka, va in parse_anchor(a_txt):
                for kb, vb in parse_anchor(b_txt):
                    src, dst = candidates(ka, va, osm, pos), candidates(kb, vb, osm, pos)
                    if not src or not dst:
                        continue
                    sp = shortest(adj, src, dst)
                    if not sp:
                        continue
                    err = (0.0 if run["min_m"] <= sp[0] <= run["max_m"] else 1e9) if unchecked else abs(sp[0] - run["m"])
                    if best is None or err < best[0]:
                        best = (err, sp[0], sp[1], (ka, kb))
            results.append(best)
        # принимаем любое направление, где длина сошлась (встречное нужно, когда прямого пути в карте нет)
        acc = [(d, r) for d, r in zip(("forward", "back"), results)
               if r and r[0] <= (0.0 if unchecked else tolerance(run["m"], r[3], run.get("parts", 1)))]
        return results, acc

    results, accepted = solve(adj, pos)
    extended = False
    if len(accepted) < 2 and run.get("parts", 1) == 1 and osm.get("pool"):
        # в одну сторону пути нет: возможно, номер дороги «рвётся» на развязке; добавляем съезды без номера
        if "graph_ext" not in osm["main"][tok]:
            osm["main"][tok]["graph_ext"] = build_graph(ways + extend_with_pool(ways, osm["pool"]))
        adj2, pos2 = osm["main"][tok]["graph_ext"]
        results2, accepted2 = solve(adj2, pos2)
        if len(accepted2) > len(accepted):
            results, accepted, extended = results2, accepted2, True
            adj, pos = adj2, pos2
    for d, r in accepted:
        cat_ways |= r[2]
    if accepted:
        d0, r0 = accepted[0]
        res["found_m"] = round(r0[1])
        res["status"] = "без проверки" if unchecked else "ок"
        res["note"] = f"привязка: {r0[3][0]} → {r0[3][1]}" + ("" if d0 == "forward" else " (по встречному направлению)") + \
            ("; через съезды развязки" if extended else "")
        if len(accepted) == 2:
            res["note"] += "; обратное направление найдено"
    else:
        best = results[0] or results[1]
        if best:
            res["found_m"] = round(best[1])
            res["status"] = "проверить"
            res["note"] = f"длина не сошлась (официально {run['m']} м), участок не окрашен"
        else:
            a_txt, b_txt = run["from"], run["to"]
            a_ok = any(candidates(k, v, osm, pos) for k, v in parse_anchor(a_txt))
            b_ok = any(candidates(k, v, osm, pos) for k, v in parse_anchor(b_txt))
            if a_ok and b_ok:
                res["note"] = "оба конца найдены, но пути между ними по дороге нет (разрыв в карте)"
            else:
                res["note"] = ("не найдено начало: " + explain(a_txt, osm, pos) if not a_ok else "") + \
                              ("; " if not a_ok and not b_ok else "") + \
                              ("не найден конец: " + explain(b_txt, osm, pos) if not b_ok else "")
    if res["status"] in ("ок", "без проверки") and not dk and len(accepted) == 1:
        res["note"] += "; вторая проезжая часть не найдена"
    res["ways"] = cat_ways
    return res


def way_len(w: dict) -> float:
    return sum(dist_m((a[1], a[2]), (b[1], b[2])) for a, b in zip(w["nodes"], w["nodes"][1:]))


def add_adjacent_links(osm: dict, painted_by_road: dict, ways_out: dict) -> int:
    """Съезды (*_link) с тем же номером и совсем короткие отрезки, касающиеся окрашенной дороги: тоже платные.
    Маршрут проезжает развязку по ним, а кратчайший путь между развязками их не включает."""
    added = 0
    for road, ids in painted_by_road.items():
        tok, dk = road_token(road)
        allw = osm["main"].get(tok, {}).get("ways", [])
        nodes = {n for w in allw if w["id"] in ids for n, _, _ in w["nodes"]}
        for _ in range(2):  # цепочка из двух-трёх коротких съездов
            grew = False
            for w in allw:
                if w["id"] in ids:
                    continue
                if not any(n in nodes for n, _, _ in w["nodes"]):
                    continue
                if w["hw"].endswith("_link") and way_len(w) <= 2500 or way_len(w) <= 150:
                    ids.add(w["id"])
                    ways_out[str(w["id"])] = "GPG" if dk else "AS"
                    nodes.update(n for n, _, _ in w["nodes"])
                    added += 1
                    grew = True
            if not grew:
                break
    return added + add_parallel_carriageways(osm, painted_by_road, ways_out)


def add_parallel_carriageways(osm: dict, painted_by_road: dict, ways_out: dict) -> int:
    """Отрезки с тем же номером, лежащие вплотную к окрашенной дороге (вторая проезжая часть, развязка):
    маршрут может ехать по ним, хотя кратчайший путь между развязками прошёл рядом."""
    added = 0
    for road, ids in painted_by_road.items():
        tok, dk = road_token(road)
        allw = osm["main"].get(tok, {}).get("ways", [])
        grid: dict[tuple[int, int], list[tuple[float, float]]] = defaultdict(list)
        for w in allw:
            if w["id"] in ids:
                for _, la, lo in w["nodes"]:
                    grid[(int(la * 200), int(lo * 200 / 0.62))].append((la, lo))  # клетка около 550 м

        def near(la: float, lo: float) -> bool:
            gx, gy = int(la * 200), int(lo * 200 / 0.62)
            return any(dist_m((la, lo), q) <= 200
                       for dx in (-1, 0, 1) for dy in (-1, 0, 1) for q in grid.get((gx + dx, gy + dy), ()))

        for w in allw:
            if w["id"] in ids or w["id"] in osm.get("private", {}):
                continue
            if all(near(la, lo) for _, la, lo in w["nodes"]):
                ids.add(w["id"])
                ways_out[str(w["id"])] = "GPG" if dk else "AS"
                added += 1
    return added


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("pbf")
    ap.add_argument("sections")
    ap.add_argument("out")
    args = ap.parse_args(argv)
    doc = json.load(open(args.sections, encoding="utf-8"))
    runs = build_runs(doc["sections"])
    osm = read_osm(args.pbf, runs + doc.get("extra_sections", []))
    ways_out: dict[str, str] = {}
    painted_by_road: dict[str, set] = defaultdict(set)
    report = []
    ok_m = tot_m = 0
    todo = []
    for run in runs:
        r = resolve_run(run, osm)
        one_side = r["status"] == "ок" and not r["road"].startswith("DK") and "вторая проезжая часть" in r["note"]
        if (r["status"] != "ок" or one_side) and run["parts"] > 1:  # цепочка не сошлась или найдена лишь одна проезжая часть: разбираем по участкам
            todo += [(x | {"parts": 1}, resolve_run({**x, "parts": 1}, osm)) for x in run["secs"]]
        else:
            todo.append((run, r))
    for x in doc.get("extra_sections", []):  # участки без официальной длины: красим, но отдельно помечаем
        todo.append((x | {"parts": 1}, resolve_run({**x, "m": None, "parts": 1}, osm)))
    for run, r in todo:
        extra = r["unchecked"]
        if not extra:
            tot_m += run["m"]
        if r["status"] == "ок" and not extra:
            ok_m += run["m"]
        if r["status"] in ("ок", "без проверки"):
            cat = "GPG" if r["road"].startswith("DK") else "AS"
            for w in r["ways"]:
                ways_out[str(w)] = cat
                painted_by_road[r["road"]].add(w)
        report.append({k: v for k, v in r.items() if k != "ways"} | {"ways_count": len(r["ways"])})
        print(f"{'✔' if r['status'] in ('ок', 'без проверки') else '✘'} {r['road']:5} {r['status']:12} "
              f"офиц. {run['m'] if run.get('m') is not None else '—':>6} м, найдено {r['found_m'] if r['found_m'] is not None else '—':>6} м  "
              f"{run['from'][:38]} → {run['to'][:38]}  {r['note']}")
    extra_links = add_adjacent_links(osm, painted_by_road, ways_out)
    if extra_links:
        print(f"Добавлено съездов и коротких отрезков при платных участках: {extra_links}.")
    private_out = {str(w): op for w, op in osm.get("private", {}).items() if str(w) not in ways_out}
    unmatched: dict[str, int] = defaultdict(int)
    for w, op in osm.get("tag_ops", {}).items():
        if str(w) not in ways_out and str(w) not in private_out:
            unmatched[op] += 1
    print(f"Платных дорог частных операторов (вне e-TOLL): {len(private_out)} отрезков карты.")
    if unmatched:
        print("Платные по тегам карты, но не из списка e-TOLL и не частные (оператор: отрезков): " +
              ", ".join(f"{k}: {v}" for k, v in sorted(unmatched.items(), key=lambda x: -x[1])[:12]))
    per: dict[str, list[float]] = defaultdict(lambda: [0.0, 0.0])
    for run, r in todo:
        if r["unchecked"]:
            continue
        per[run["road"]][1] += run["m"]
        if r["status"] == "ок":
            per[run["road"]][0] += run["m"]
    print("\nПо дорогам (найдено / всего, км):")
    print("  " + "  ".join(f"{k}: {v[0] / 1000:.0f}/{v[1] / 1000:.0f}" for k, v in sorted(per.items())))
    print(f"\nОкрашено {ok_m / 1000:.1f} км из {tot_m / 1000:.1f} км официального списка, дорог в OSM: {len(ways_out)}.")
    bad = [r for r in report if r["status"] not in ("ок", "без проверки")]
    if bad:
        print(f"Не сошлось: {len(bad)} цепочек. Они НЕ окрашены (см. отчёт в {args.out}).")
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump({"source": doc.get("source"), "effective": doc.get("effective"),
                   "official_total_m": tot_m, "resolved_m": ok_m, "max_way_id": osm.get("max_way_id"),
                   "private": private_out, "tag_ops_unmatched": dict(unmatched),
                   "ways": ways_out, "report": report},
                  f, ensure_ascii=False, separators=(",", ":"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
