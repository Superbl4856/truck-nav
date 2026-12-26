#!/usr/bin/env python3
"""ТОЛЬКО ДИАГНОСТИКА: почему участки официального списка e-TOLL не находятся на карте OSM.

Ничего не красит и не меняет: читает карту и официальный список (scripts/toll_sections.json),
пишет отчёты в папку data/:
    toll_diagnostics.txt          главный отчёт (проблемные участки по Польше + подробно Гданьск и Гдыня)
    toll_diagnostics_sections.csv каждый из 1037 участков одной строкой
    toll_diagnostics_junctions.csv названия развязок из списка и их названия в OSM

Запуск (Docker, см. diagnose.bat):
    python scripts/diagnose_toll_sections.py valhalla_data/poland-latest.osm.pbf scripts/toll_sections.json data
"""
from __future__ import annotations

import csv
import difflib
import heapq
import json
import math
import os
import re
import sys
from collections import Counter, defaultdict

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import resolve_toll_sections as rs  # noqa: E402  (только читаем его функции, файл не меняем)

MT = {"motorway", "motorway_link", "trunk", "trunk_link"}
ROADS = MT | {"primary", "primary_link", "secondary", "secondary_link"}
TRICITY = (54.20, 54.62, 18.25, 18.95)  # lat_min, lat_max, lon_min, lon_max
TRICITY_WORDS = ("gda", "gdy", "rusocin", "chwaszcz", "miszewo", "straszyn", "kowale", "szadol", "karczem",
                 "osowa", "owczarn", "lotnisko", "wielki kack", "chwarzno", "rdest")
SNAP_OK_M = 300.0
LEN_OK = 0.10


# ---------------------------------------------------------------- чтение карты
def read_all(pbf: str, wanted: set[str], cross_refs: set[str]) -> dict:
    import osmium

    rel_tok: dict[int, set[str]] = defaultdict(set)
    relations = []
    for o in osmium.FileProcessor(pbf, osmium.osm.RELATION).with_filter(osmium.filter.KeyFilter("route")):
        t = o.tags
        if t.get("route") != "road" or not t.get("ref"):
            continue
        refs = [x.strip() for x in t.get("ref").split(";") if x.strip()]
        mem = [m.ref for m in o.members if m.type == "w"]
        relations.append({"id": o.id, "ref": t.get("ref"), "name": t.get("name", ""), "ways": len(mem), "mem": mem if
                          any(r in wanted or re.fullmatch(r"[AS]\d+", r) for r in refs) else []})
        for r in refs:
            if r in wanted or r in cross_refs:
                for w in mem:
                    rel_tok[w].add(r)

    ways: dict[int, dict] = {}
    mt: dict[int, dict] = {}
    for o in osmium.FileProcessor(pbf, osmium.osm.WAY).with_filter(osmium.filter.KeyFilter("highway")):
        t = o.tags
        hw = t.get("highway")
        if hw not in ROADS:
            continue
        ref = t.get("ref", "")
        toks = [x.strip() for x in ref.split(";") if x.strip()]
        rtoks = sorted(rel_tok.get(o.id, ()))
        alltok = set(toks) | set(rtoks)
        is_road = any(x in wanted or x in cross_refs for x in alltok)  # номер или relation — из списка e-TOLL
        if hw not in MT and not is_road:
            continue
        ids = [n.ref for n in o.nodes]
        if len(ids) < 2:
            continue
        w = {"id": o.id, "hw": hw, "ref": ref, "rel_ref": rtoks, "name": t.get("name", ""),
             "oneway": rs._oneway(t, hw), "ids": ids, "own_toks": set(toks), "rel_toks": set(rtoks), "toks": alltok}
        if is_road:
            ways[o.id] = w          # ТОЛЬКО эти отрезки попадают в графы конкретных дорог (S5, S6, S7 ...)
        if hw in MT:
            mt[o.id] = w            # общий пул автомагистралей/скоростных: лишь для поиска альтернатив и справки

    junctions, places = [], []
    for o in osmium.FileProcessor(pbf, osmium.osm.NODE).with_filter(osmium.filter.KeyFilter("highway", "place")):
        if not o.location.valid():
            continue
        t = o.tags
        nm = t.get("name", "")
        if t.get("highway") == "motorway_junction":
            junctions.append({"id": o.id, "name": nm, "ref": t.get("ref", ""), "lat": o.location.lat,
                              "lon": o.location.lon})
        elif t.get("place") in rs.PLACES and nm:
            places.append({"id": o.id, "name": nm, "kind": t.get("place"), "lat": o.location.lat,
                           "lon": o.location.lon})

    need = {n for w in list(ways.values()) + list(mt.values()) for n in w["ids"]}
    coord: dict[int, tuple[float, float]] = {}
    for o in osmium.FileProcessor(pbf, osmium.osm.NODE).with_filter(osmium.filter.IdFilter(list(need))):
        if o.location.valid():
            coord[o.id] = (o.location.lat, o.location.lon)
    for w in {**mt, **ways}.values():
        w["nodes"] = [(i, *coord[i]) for i in w["ids"] if i in coord]
    ways = {k: w for k, w in ways.items() if len(w["nodes"]) >= 2}
    mt = {k: w for k, w in mt.items() if len(w["nodes"]) >= 2}
    return {"ways": ways, "mt": mt, "all": {**mt, **ways}, "junctions": junctions, "places": places,
            "relations": relations}


# ---------------------------------------------------------------- графы
class Graph:
    def __init__(self, ways: list[dict]):
        self.ways = ways
        self.adj: dict[int, list[tuple[int, float, int]]] = defaultdict(list)
        self.pos: dict[int, tuple[float, float]] = {}
        self.grid: dict[tuple[int, int], list[int]] = defaultdict(list)
        und: dict[int, set[int]] = defaultdict(set)
        for w in ways:
            pts = w["nodes"]
            for (a, la, lo), (b, lb, lc) in zip(pts, pts[1:]):
                self.pos[a], self.pos[b] = (la, lo), (lb, lc)
                d = rs.dist_m((la, lo), (lb, lc))
                if w["oneway"] >= 0:
                    self.adj[a].append((b, d, w["id"]))
                if w["oneway"] <= 0:
                    self.adj[b].append((a, d, w["id"]))
                und[a].add(b)
                und[b].add(a)
        for n, (la, lo) in self.pos.items():
            self.grid[(int(la * 100), int(lo * 100))].append(n)
        self.comp: dict[int, int] = {}
        for s in self.pos:
            if s in self.comp:
                continue
            stack = [s]
            self.comp[s] = s
            while stack:
                u = stack.pop()
                for v in und[u]:
                    if v not in self.comp:
                        self.comp[v] = s
                        stack.append(v)

    def nearest(self, pt, limit_m: float):
        best, bid = limit_m, None
        r = int(limit_m / 600) + 1
        gx, gy = int(pt[0] * 100), int(pt[1] * 100)
        for dx in range(-r, r + 1):
            for dy in range(-r, r + 1):
                for n in self.grid.get((gx + dx, gy + dy), ()):
                    d = rs.dist_m(self.pos[n], pt)
                    if d < best:
                        best, bid = d, n
        return bid, (best if bid is not None else None)


def path(g: Graph, a: int, b: int):
    """Кратчайший путь a→b: (длина, [way id по порядку без повторов], {way id: метров пути по нему}) или None."""
    heap = [(0.0, a)]
    best = {a: 0.0}
    prev: dict[int, tuple[int, int]] = {}
    while heap:
        d, u = heapq.heappop(heap)
        if d > best.get(u, 1e18):
            continue
        if u == b:
            seq, per, cur = [], defaultdict(float), b
            while cur in prev:
                p, w = prev[cur]
                per[w] += rs.dist_m(g.pos[p], g.pos[cur])
                if not seq or seq[-1] != w:
                    seq.append(w)
                cur = p
            return d, seq[::-1], dict(per)
        for v, w, wid in g.adj.get(u, ()):
            nd = d + w
            if nd < best.get(v, 1e18):
                best[v] = nd
                prev[v] = (u, wid)
                heapq.heappush(heap, (nd, v))
    return None


# ---------------------------------------------------------------- названия
def strip_city(n: str) -> list[str]:
    parts = n.split()
    return [" ".join(parts[k:]) for k in (1, 2) if len(parts) > k and len(" ".join(parts[k:])) >= 4]


def name_candidates(kind: str, val: str, osm: dict, idx: dict) -> list[dict]:
    """Все подходящие по названию объекты OSM: (класс совпадения, имя, координаты)."""
    out = []
    vs = rs.variants(val)
    pool = idx["junction"] if kind == "junction" else idx["place"]
    for v in vs:
        for it in pool.get(v, ()):
            out.append({"cls": "точное", **it})
    if not out:
        loose = {x for v in vs for x in strip_city(v)}
        for key, items in pool.items():
            if key in loose or any(key.endswith(" " + x) or key == x for x in loose):
                for it in items:
                    out.append({"cls": "без города", **it})
        if not out:
            names = list(pool)
            for v in vs[:1]:
                for key in difflib.get_close_matches(v, names, n=3, cutoff=0.78):
                    for it in pool[key]:
                        out.append({"cls": f"похожее ({difflib.SequenceMatcher(None, v, key).ratio():.2f})", **it})
    return out


def build_index(osm: dict) -> dict:
    jn: dict[str, list[dict]] = defaultdict(list)
    for j in osm["junctions"]:
        nm = rs.norm(j["name"])
        if nm.startswith("wezel "):
            nm = nm[6:]
        if nm:
            jn[nm].append({"name": j["name"], "lat": j["lat"], "lon": j["lon"], "ref": j["ref"], "osm_id": j["id"]})
    pl: dict[str, list[dict]] = defaultdict(list)
    for p in osm["places"]:
        pl[rs.norm(p["name"])].append({"name": p["name"], "lat": p["lat"], "lon": p["lon"], "ref": p["kind"],
                                       "osm_id": p["id"]})
    return {"junction": jn, "place": pl}


# ---------------------------------------------------------------- анализ участка
def graph_for(tok: str, osm: dict, cache: dict) -> Graph:
    if tok not in cache:
        # только отрезки с ref этой дороги или состоящие в её relation; общий пул motorway/trunk сюда не попадает
        cache[tok] = Graph([w for w in osm["ways"].values() if tok in w["own_toks"] or tok in w["rel_toks"]])
    return cache[tok]


def anchor_report(text: str, g: Graph, osm: dict, idx: dict, cross_nodes: dict) -> dict:
    """Лучшая привязка конца участка к графу дороги и все кандидаты."""
    cands = []
    for kind, val in rs.parse_anchor(text):
        if kind == "cross":
            nodes = sorted(n for n in cross_nodes.get(val, ()) if n in g.pos)
            reps: list[int] = []
            for n in nodes:  # узлы одного перекрёстка (ближе 250 м) считаем одним пересечением
                if all(rs.dist_m(g.pos[n], g.pos[r]) > 250 for r in reps):
                    reps.append(n)
            for n in reps[:12]:
                cands.append({"kind": kind, "cls": "пересечение", "name": f"дорога {val}", "lat": g.pos[n][0],
                              "lon": g.pos[n][1], "ref": val, "node": n, "snap": 0.0})
            if not reps:
                cands.append({"kind": kind, "cls": "нет", "name": f"дорога {val}", "node": None, "snap": None})
            continue
        found = name_candidates(kind, val, osm, idx)
        if not found:
            cands.append({"kind": kind, "cls": "нет", "name": val, "node": None, "snap": None})
        for it in found:
            n, d = g.nearest((it["lat"], it["lon"]), 3000 if kind == "place" else 1500)
            cands.append({"kind": kind, "cls": it["cls"], "name": it["name"], "lat": it["lat"], "lon": it["lon"],
                          "ref": it.get("ref", ""), "node": n, "snap": d})
    good = [c for c in cands if c["node"] is not None]
    for c in good:
        c["rank"] = rank(c)
    good.sort(key=lambda c: c["rank"])
    return {"cands": cands, "good": good, "best": good[0] if good else None}


CLS_PENALTY = {"точное": 0.0, "пересечение": 0.0, "без города": 600.0}


def rank(c: dict) -> float:
    """Чем меньше, тем обоснованнее привязка: расстояние до дороги плюс штраф за неточное название.
    Центр населённого пункта обычно дальше от дороги, чем сама развязка, поэтому у него небольшая надбавка 300 м.
    Далёкая развязка не вытесняет значительно более близкую точку: решает сумма, а не тип."""
    return c["snap"] + CLS_PENALTY.get(c["cls"], 1000.0) + (300.0 if c["kind"] == "place" else 0.0)


def choose_pair(g: Graph, A: dict, B: dict, m: float):
    """Выбор пары (начало, конец) среди лучших кандидатов: учитываем географию участка, то есть насколько
    длина пути между точками близка к официальной, плюс обоснованность каждой привязки."""
    la, lb = A["good"][:6], B["good"][:6]
    best = None
    for ca in la:
        for cb in lb:
            res = []
            for src, dst, lab in ((ca["node"], cb["node"], "вперёд"), (cb["node"], ca["node"], "назад")):
                p = path(g, src, dst)
                if p:
                    res.append((lab, p))
            if not res:
                continue
            lab, p = min(res, key=lambda x: abs(x[1][0] - m))
            score = abs(p[0] - m) + ca["rank"] + cb["rank"]
            if best is None or score < best[0]:
                best = (score, ca, cb, res)
    return best, len(la) * len(lb)


def analyse(sec: dict, osm: dict, idx: dict, cache: dict, cross_nodes: dict, any_g: Graph) -> dict:
    road, tok = sec["road"], rs.road_token(sec["road"])[0]
    g = graph_for(tok, osm, cache)
    row = {"road": road, "from": sec["from"], "to": sec["to"], "official_m": sec["m"], "verdict": "", "why": "",
           "found_m": None, "pct": None, "snap_a": None, "snap_b": None, "straight_m": None, "refs_on_path": "",
           "ways_in_ref_graph": len(g.ways)}
    if not g.ways:
        row.update(verdict="НЕТ ДОРОГИ", why=f"в карте нет ни одной дороги с номером {tok}")
        return row
    A = anchor_report(sec["from"], g, osm, idx, cross_nodes)
    B = anchor_report(sec["to"], g, osm, idx, cross_nodes)
    row["A"], row["B"] = A, B
    a, b = A["best"], B["best"]
    pair, npairs = choose_pair(g, A, B, sec["m"]) if a and b else (None, 0)
    if pair:
        _, a, b, _ = pair
    row["snap_a"] = None if not a else round(a["snap"])
    row["snap_b"] = None if not b else round(b["snap"])
    row["match_a"] = f'{a["kind"]}/{a["cls"]}:{a["name"]}' if a else "нет"
    row["match_b"] = f'{b["kind"]}/{b["cls"]}:{b["name"]}' if b else "нет"
    if not a or not b:
        miss = [("начало", sec["from"]) for x in (a,) if not x] + [("конец", sec["to"]) for x in (b,) if not x]
        row.update(verdict="НЕТ НАЗВАНИЯ", why="не привязалось: " + "; ".join(f"{k} «{t}»" for k, t in miss) +
                   " (нет объекта с таким названием рядом с дорогой " + tok + ")")
        row["any_ref"] = any_ref_try(sec, osm, idx, any_g, cross_nodes)
        return row
    row["straight_m"] = round(rs.dist_m(g.pos[a["node"]], g.pos[b["node"]]))
    far = [x for x in (("начало", a), ("конец", b)) if x[1]["snap"] > SNAP_OK_M]
    res = []
    if pair:
        res = pair[3]
    if not res:
        same = g.comp[a["node"]] == g.comp[b["node"]]
        if not same:
            gap = gap_info(g, a["node"], b["node"], osm)
            row.update(verdict="РАЗРЫВ", why="начало и конец найдены, но лежат на несвязанных кусках дороги " + tok + "; " + gap)
        else:
            row.update(verdict="НЕТ ПУТИ", why="кусок дороги связан, но в разрешённом направлении (односторонняя) пути нет")
        row["any_ref"] = any_ref_try(sec, osm, idx, any_g, cross_nodes)
        return row
    lab, (d, seq, per) = min(res, key=lambda x: abs(x[1][0] - sec["m"]))
    row["found_m"] = round(d)
    row["pct"] = round(100 * d / sec["m"], 1)
    refs: Counter = Counter()
    own_m = rel_m = 0.0
    for wid, ln in per.items():  # per: метры по каждому отрезку карты, посчитанные по пройденным рёбрам, один раз
        w = osm["all"][wid]
        refs[("ref=" + (w["ref"] or "-")) + (" relation=" + ",".join(w["rel_ref"]) if w["rel_ref"] else "")] += ln
        if tok in w["own_toks"]:
            own_m += ln
        else:
            rel_m += ln
    assert abs(own_m + rel_m - d) < 1.0, "сумма метров по отрезкам должна равняться длине пути"
    row["refs_on_path"] = "; ".join(f"{k}: {v / 1000:.2f} км" for k, v in refs.most_common(4))
    row["dir"] = lab
    if npairs > 1:
        row["choice"] = f"выбрана пара из {npairs} возможных: путь ближе всего к официальной длине при обоснованной привязке"
    row["membership"] = f"свой ref={tok}: {own_m / 1000:.2f} км; только по relation {tok}: {rel_m / 1000:.2f} км"
    bad = []
    if abs(d - sec["m"]) / sec["m"] > LEN_OK:
        bad.append(f"длина {row['pct']}% от официальной")
    if far:
        bad.append("точка привязки далеко от дороги: " + ", ".join(f"{k} {round(x['snap'])} м" for k, x in far))
    if a["cls"] not in ("точное", "пересечение") or b["cls"] not in ("точное", "пересечение"):
        bad.append(f"привязка не по точному названию ({a['cls']}/{b['cls']})")
    if d > 1.6 * max(row["straight_m"], 1) and d > 3000:
        bad.append(f"путь в {d / max(row['straight_m'], 1):.1f} раза длиннее прямой (возможен объезд)")
    row["verdict"] = "ОК" if not bad else "СОМНИТЕЛЬНО"
    row["why"] = "; ".join(bad)
    if bad:
        row["any_ref"] = any_ref_try(sec, osm, idx, any_g, cross_nodes)
    return row


def gap_info(g: Graph, a: int, b: int, osm: dict) -> str:
    ca, cb = g.comp[a], g.comp[b]
    A = [n for n, c in g.comp.items() if c == ca and rs.dist_m(g.pos[n], g.pos[a]) < 15000][:4000]
    B = [n for n, c in g.comp.items() if c == cb and rs.dist_m(g.pos[n], g.pos[b]) < 15000][:4000]
    best = (1e18, None, None)
    gb: dict[tuple[int, int], list[int]] = defaultdict(list)
    for n in B:
        gb[(int(g.pos[n][0] * 100), int(g.pos[n][1] * 100))].append(n)
    for n in A:
        gx, gy = int(g.pos[n][0] * 100), int(g.pos[n][1] * 100)
        for dx in range(-3, 4):
            for dy in range(-3, 4):
                for m in gb.get((gx + dx, gy + dy), ()):
                    d = rs.dist_m(g.pos[n], g.pos[m])
                    if d < best[0]:
                        best = (d, n, m)
    if best[1] is None:
        return "ближайшее место стыка не найдено (куски далеко друг от друга)"
    mid = ((g.pos[best[1]][0] + g.pos[best[2]][0]) / 2, (g.pos[best[1]][1] + g.pos[best[2]][1]) / 2)
    near = nearby_ways(osm, mid, 400)
    return (f"разрыв {round(best[0])} м около {mid[0]:.5f},{mid[1]:.5f}; "
            f"что лежит рядом (другие дороги): {near or 'ничего подходящего'}")


def nearby_ways(osm: dict, pt, r: float) -> str:
    out = Counter()
    for w in osm["mt"].values():
        if any(rs.dist_m((la, lo), pt) <= r for _, la, lo in w["nodes"]):
            out[f'{w["hw"]} ref={w["ref"] or "-"} name={w["name"] or "-"} #{w["id"]}'] += 1
    return "; ".join(list(out)[:6])


def any_ref_try(sec: dict, osm: dict, idx: dict, any_g: Graph, cross_nodes: dict) -> str:
    """Тот же участок, но по ЛЮБЫМ автомагистралям и скоростным дорогам (без проверки номера)."""
    A = [c for c in anchor_report(sec["from"], any_g, osm, idx, cross_nodes)["cands"] if c["node"] is not None][:6]
    B = [c for c in anchor_report(sec["to"], any_g, osm, idx, cross_nodes)["cands"] if c["node"] is not None][:6]
    if not A or not B:
        return "по любым дорогам тоже не найдено начало/конец"
    best = None
    for ca in A:
        for cb in B:
            for s, t in ((ca["node"], cb["node"]), (cb["node"], ca["node"])):
                p = path(any_g, s, t)
                if p and (best is None or abs(p[0] - sec["m"]) < abs(best[0] - sec["m"])):
                    best = p
    if not best:
        return "по любым дорогам пути нет"
    refs = Counter()
    for wid, ln in best[2].items():
        w = osm["all"][wid]
        refs[("ref=" + (w["ref"] or "-")) + (" relation=" + ",".join(w["rel_ref"]) if w["rel_ref"] else "")] += ln
    return (f"по любым дорогам путь {round(best[0])} м = {100 * best[0] / sec['m']:.0f}% официальной; номера дорог на пути: "
            + "; ".join(f"{k}: {v / 1000:.2f} км" for k, v in refs.most_common(5)))


# ---------------------------------------------------------------- отчёт
def fmt_cand(c: dict) -> str:
    if c["node"] is None and c["cls"] == "нет":
        return f'   [{c["kind"]}] «{c["name"]}»: в карте не найдено'
    loc = f'{c.get("lat", 0):.5f},{c.get("lon", 0):.5f}' if c.get("lat") else "-"
    snap = "не привязалась к дороге" if c["snap"] is None else f'до дороги {round(c["snap"])} м'
    return f'   [{c["kind"]}] {c["cls"]}: «{c["name"]}» ref={c.get("ref", "")} координаты {loc}, {snap}'


def section_block(row: dict) -> list[str]:
    L = [f'--- {row["road"]}: {row["from"]}  ->  {row["to"]}',
         f'    официально {row["official_m"]} м; найдено {row["found_m"]} м ({row["pct"]}%); прямая между точками {row["straight_m"]} м; '
         f'расстояние привязки: начало {row["snap_a"]} м, конец {row["snap_b"]} м',
         f'    ВЕРДИКТ: {row["verdict"]}. {row["why"]}']
    if row.get("choice"):
        L.append(f'    {row["choice"]}')
    if row.get("refs_on_path"):
        L.append(f'    на найденном пути (граф дороги {row["road"]}): {row["refs_on_path"]}')
        L.append(f'    принадлежность дороге: {row.get("membership", "")}')
    if row.get("any_ref"):
        L.append(f'    СПРАВКА (общий граф всех автомагистралей, на вердикт не влияет): {row["any_ref"]}')
    for lab, key in (("начало", "A"), ("конец", "B")):
        if key in row:
            L.append(f"    {lab}:")
            L += [fmt_cand(c) for c in row[key]["cands"]]
    return L


def in_tricity(lat: float, lon: float) -> bool:
    return TRICITY[0] <= lat <= TRICITY[1] and TRICITY[2] <= lon <= TRICITY[3]


def tricity_inventory(osm: dict) -> list[str]:
    L = ["", "=" * 100, "ГДАНЬСК / ГДЫНЯ: ЧТО РЕАЛЬНО ЕСТЬ В OSM (район lat 54.20-54.62, lon 18.25-18.95)", "=" * 100, "",
         "Развязки (highway=motorway_junction): название | ref | координаты | ближайшая автомагистраль/трасса"]
    for j in sorted((x for x in osm["junctions"] if in_tricity(x["lat"], x["lon"])), key=lambda x: (x["lat"], x["lon"])):
        near = nearby_ways(osm, (j["lat"], j["lon"]), 250)
        L.append(f'  {j["name"] or "(без названия)":32} | ref={j["ref"] or "-":6} | {j["lat"]:.5f},{j["lon"]:.5f} | {near}')
    L += ["", "Дороги motorway/trunk (с съездами) в районе, сгруппировано по (тип, ref, название): отрезков и километров"]
    agg: dict[tuple, list] = defaultdict(lambda: [0, 0.0, set()])
    for w in osm["mt"].values():
        if not any(in_tricity(la, lo) for _, la, lo in w["nodes"][:: max(1, len(w["nodes"]) // 3)]):
            continue
        k = (w["hw"], w["ref"] or "-", w["name"] or "-", ",".join(w["rel_ref"]) or "-")  # ref отрезка и ref relation — раздельно
        agg[k][0] += 1
        agg[k][1] += sum(rs.dist_m((a[1], a[2]), (b[1], b[2])) for a, b in zip(w["nodes"], w["nodes"][1:])) / 1000
        agg[k][2].add(w["id"])
    for k, v in sorted(agg.items(), key=lambda x: (x[0][1], -x[1][1])):
        L.append(f"  {k[0]:14} ref отрезка={k[1]:10} ref relation={k[3]:8} name={k[2][:40]:40} отрезков {v[0]:4}, {v[1]:6.1f} км  "
                 f"(id: {', '.join(map(str, sorted(v[2])[:5]))})")
    L += ["", "Маршруты-отношения route=road с номерами S6, S7, S1, A1 (все в Польше):"]
    for r in osm["relations"]:
        if re.fullmatch(r"(S6|S7|S1|A1|S5)(;.*)?", r["ref"]):
            L.append(f'  relation {r["id"]} ref={r["ref"]} name={r["name"][:50]} участков-way {r["ways"]}')
    return L


def main(argv=None) -> int:
    pbf, secs_path, outdir = (argv or sys.argv[1:])[:3]
    doc = json.load(open(secs_path, encoding="utf-8"))
    secs = doc["sections"]
    wanted, cross = set(), set()
    for s in secs:
        wanted.add(rs.road_token(s["road"])[0])
        for key in ("from", "to"):
            for kind, val in rs.parse_anchor(s[key]):
                if kind == "cross":
                    cross.add(val)
    print("Читаю карту (1-2 минуты)...")
    osm = read_all(pbf, wanted, cross)
    print(f"В карте: дорог {len(osm['ways'])}, развязок {len(osm['junctions'])}, населённых пунктов {len(osm['places'])}")
    idx = build_index(osm)
    cross_nodes: dict[str, set[int]] = defaultdict(set)
    for w in osm["ways"].values():
        for t in w["toks"]:
            if t in cross:
                cross_nodes[t].update(n for n, _, _ in w["nodes"])
    any_g = Graph(list(osm["mt"].values()))  # общий граф: только для справки «что есть рядом», вердикт по нему не выставляется
    cache: dict = {}
    rows = []
    for i, s in enumerate(secs, 1):
        rows.append(analyse(s, osm, idx, cache, cross_nodes, any_g))
        if i % 100 == 0:
            print(f"  разобрано {i} из {len(secs)}")

    os.makedirs(outdir, exist_ok=True)
    cols = ["road", "from", "to", "official_m", "found_m", "pct", "straight_m", "snap_a", "snap_b", "match_a", "match_b",
            "refs_on_path", "membership", "verdict", "why", "any_ref"]
    with open(os.path.join(outdir, "toll_diagnostics_sections.csv"), "w", encoding="utf-8-sig", newline="") as f:
        wr = csv.writer(f, delimiter=";")
        wr.writerow(cols)
        for r in rows:
            wr.writerow([r.get(c, "") for c in cols])
    with open(os.path.join(outdir, "toll_diagnostics_junctions.csv"), "w", encoding="utf-8-sig", newline="") as f:
        wr = csv.writer(f, delimiter=";")
        wr.writerow(["official_name", "match_class", "osm_name", "osm_ref", "lat", "lon"])
        seen = set()
        for s in secs:
            for key in ("from", "to"):
                for kind, val in rs.parse_anchor(s[key]):
                    if kind != "junction" or val in seen:
                        continue
                    seen.add(val)
                    c = name_candidates("junction", val, osm, idx)
                    if not c:
                        wr.writerow([val, "НЕТ", "", "", "", ""])
                    for it in c[:3]:
                        wr.writerow([val, it["cls"], it["name"], it["ref"], f'{it["lat"]:.5f}', f'{it["lon"]:.5f}'])

    tot = sum(r["official_m"] for r in rows)
    cnt = Counter(r["verdict"] for r in rows)
    km = Counter()
    for r in rows:
        km[r["verdict"]] += r["official_m"]
    L = ["ДИАГНОСТИКА СОПОСТАВЛЕНИЯ УЧАСТКОВ e-TOLL С КАРТОЙ OSM (ничего не менялось)", "",
         f"Участков в официальном списке: {len(rows)}, всего {tot / 1000:.1f} км", "", "Итог по вердиктам (участков / км):"]
    for k in ("ОК", "СОМНИТЕЛЬНО", "РАЗРЫВ", "НЕТ ПУТИ", "НЕТ НАЗВАНИЯ", "НЕТ ДОРОГИ"):
        L.append(f"  {k:14} {cnt.get(k, 0):5} участков  {km.get(k, 0) / 1000:8.1f} км")
    L += ["", "ОК = найден путь, длина в пределах ±10% от официальной, оба конца привязаны по точному названию не дальше "
          f"{int(SNAP_OK_M)} м от дороги. Всё остальное требует проверки.", "",
          "=" * 100, "ТАБЛИЦА ПРОБЛЕМНЫХ УЧАСТКОВ ПО ВСЕЙ ПОЛЬШЕ (по убыванию длины)", "=" * 100]
    for r in sorted((r for r in rows if r["verdict"] != "ОК"), key=lambda r: -r["official_m"]):
        pct = f'{r["pct"]}%' if r["pct"] is not None else "-"
        L.append(f'{r["verdict"]:12} {r["road"]:5} {r["official_m"]:6} м найдено {str(r["found_m"]):>6} ({pct:>6}) | '
                 f'{r["from"][:34]} -> {r["to"][:34]} | {r["why"][:230]}')
    L += tricity_inventory(osm)
    L += ["", "=" * 100, "ГДАНЬСК / ГДЫНЯ: ПОДРОБНО ПО УЧАСТКАМ СПИСКА", "=" * 100, ""]
    for r in rows:
        txt = rs.norm(r["from"] + " " + r["to"])
        if r["road"] in ("S6", "S7", "A1", "S1") and any(w in txt for w in TRICITY_WORDS):
            L += section_block(r) + [""]
    L += ["", "ЧЕЙ НОМЕР У Gdynia Port – Chwarzno – Wielki Kack (по пути, найденному по любым дорогам):"]
    for r in rows:
        if r["road"] in ("S6", "S7") and ("chwarzno" in rs.norm(r["from"] + r["to"]) or "gdynia port" in rs.norm(r["from"] + r["to"])
                                          or "wielki kack" in rs.norm(r["from"] + r["to"])):
            L.append(f'  {r["road"]} {r["from"]} -> {r["to"]}: {r.get("any_ref") or r.get("refs_on_path") or "см. блок выше"}')
    L += ["", "Названия развязок из списка (Гданьск/Гдыня) и что нашлось в OSM:"]
    seen = set()
    for s in secs:
        if s["road"] not in ("S6", "S7", "A1"):
            continue
        for key in ("from", "to"):
            for kind, val in rs.parse_anchor(s[key]):
                if kind != "junction" or val in seen or not any(w in rs.norm(val) for w in TRICITY_WORDS):
                    continue
                seen.add(val)
                c = name_candidates("junction", val, osm, idx)
                L.append(f"  «{val}» -> " + ("; ".join(f'{x["cls"]} «{x["name"]}» ref={x["ref"]} {x["lat"]:.5f},{x["lon"]:.5f}'
                                                       for x in c[:3]) or "В OSM НЕТ развязки с таким или похожим названием"))
    text = "\n".join(L)
    with open(os.path.join(outdir, "toll_diagnostics.txt"), "w", encoding="utf-8") as f:
        f.write(text)
    print("\n".join(L[:14]))
    print(f"\nПодробный отчёт: {os.path.join(outdir, 'toll_diagnostics.txt')} ({len(text) // 1024} КБ)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
