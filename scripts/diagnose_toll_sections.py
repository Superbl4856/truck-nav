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
# географические ворота (все значения можно менять; проверяются тестами)
NEIGH_K, NEIGH_ADD = 1.3, 1500.0     # точка не дальше NEIGH_K*L+NEIGH_ADD м от надёжной точки соседнего участка длиной L
PAIR_K, PAIR_ADD = 1.25, 800.0       # прямая между концами участка не больше PAIR_K*L+PAIR_ADD м, иначе пара отклоняется
PAIR_SUSPECT = 1.10                  # прямая длиннее 1.10*L — подозрительно
AMBIG_M = 500.0                      # варианты точки ближе друг к другу считаются одной и той же развязкой
GAP_MAX_M = 1500.0                   # больший зазор между концами кусков дороги разрывом не считаем
TOP_N = 8                            # сколько лучших кандидатов с каждого конца перебирается попарно


# ---------------------------------------------------------------- чтение карты
def read_all(pbf: str, wanted: set[str], cross_refs: set[str]) -> dict:
    import osmium

    rel_tok: dict[int, set[str]] = defaultdict(set)
    rel_ids: dict[int, set[int]] = defaultdict(set)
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
                    rel_ids[w].add(o.id)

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
             "oneway": rs._oneway(t, hw), "ids": ids, "rel_ids": sorted(rel_ids.get(o.id, ())), "own_toks": set(toks), "rel_toks": set(rtoks), "toks": alltok}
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
        self.nw: dict[int, set[int]] = defaultdict(set)   # узел -> id отрезков, которые через него проходят
        for w in ways:
            for i, _, _ in w["nodes"]:
                self.nw[i].add(w["id"])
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
        self.und = und
        self.byid = {w["id"]: w for w in ways}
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


def path(g: Graph, a: int, b: int, limit: float | None = None):
    """Кратчайший путь a→b: (длина, [way id по порядку без повторов], {way id: метров пути по нему}) или None."""
    heap = [(0.0, a)]
    best = {a: 0.0}
    prev: dict[int, tuple[int, int]] = {}
    while heap:
        d, u = heapq.heappop(heap)
        if d > best.get(u, 1e18):
            continue
        if limit is not None and d > limit:
            return None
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
    """Все кандидаты для конца участка и их привязка к графу дороги (без географической проверки)."""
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
                              "lon": g.pos[n][1], "ref": val, "node": n, "snap": 0.0, "osm_id": n, "q": val})
            if not reps:
                cands.append({"kind": kind, "cls": "нет", "name": f"дорога {val}", "node": None, "snap": None, "q": val})
            continue
        found = name_candidates(kind, val, osm, idx)
        if not found:
            cands.append({"kind": kind, "cls": "нет", "name": val, "node": None, "snap": None, "q": val})
        for it in found:
            n, d = g.nearest((it["lat"], it["lon"]), 3000 if kind == "place" else 1500)
            cands.append({"kind": kind, "cls": it["cls"], "name": it["name"], "lat": it["lat"], "lon": it["lon"],
                          "ref": it.get("ref", ""), "node": n, "snap": d, "osm_id": it.get("osm_id"), "q": val})
    return {"cands": cands}


CLS_PENALTY = {"точное": 0.0, "пересечение": 0.0, "без города": 600.0}


def rank(c: dict) -> float:
    """Чем меньше, тем обоснованнее привязка: расстояние до дороги плюс штраф за неточное название.
    Центр населённого пункта обычно дальше от дороги, чем сама развязка, поэтому у него небольшая надбавка 300 м.
    Далёкая развязка не вытесняет значительно более близкую точку: решает сумма, а не тип."""
    return c["snap"] + CLS_PENALTY.get(c["cls"], 1000.0) + (300.0 if c["kind"] == "place" else 0.0)


def desc_way(w: dict) -> str:
    return f'#{w["id"]} {w["hw"]} ref={w["ref"] or "-"} name={w["name"] or "-"}' + (
        f' relation={",".join(map(str, w["rel_ids"]))}' if w.get("rel_ids") else "")


# ---------------------------------------------------------------- география: соседние участки
def get_rep(ctx: dict, tok: str, text: str, g: Graph, osm: dict, idx: dict, cross_nodes: dict) -> dict:
    k = (tok, rs.norm(text))
    if k not in ctx["rep"]:
        ctx["rep"][k] = anchor_report(text, g, osm, idx, cross_nodes)
    return ctx["rep"][k]


def reliable_point(rep: dict, g: Graph):
    """Надёжная точка конца участка: точное название, ровно одно место на дороге (все совпадения в одном кластере)
    и привязка не дальше SNAP_OK_M. Иначе None: такой точке доверять как опоре для соседей нельзя."""
    ex = [c for c in rep["cands"] if c["node"] is not None and c["cls"] in ("точное", "пересечение")]
    if not ex:
        return None
    reps: list = []
    for c in ex:
        p = g.pos[c["node"]]
        if all(rs.dist_m(p, q) > AMBIG_M for q in reps):
            reps.append(p)
    if len(reps) != 1 or min(c["snap"] for c in ex) > SNAP_OK_M:
        return None
    return reps[0]


def _neighbours(secs: list, toks: list, refpt: dict, by_to: dict, by_from: dict) -> list[dict]:
    """Для каждого участка: надёжные точки дальних концов соседей. Предыдущий участок j (его конец = наше начало)
    даёт опору в своём НАЧАЛЕ secs[j]["from"]; следующий (его начало = наш конец) — в своём КОНЦЕ secs[j]["to"]."""
    nb = []
    for i, s in enumerate(secs):
        fa, fb = [], []
        for j in by_to[(toks[i], rs.norm(s["from"]))]:
            P = refpt.get((toks[i], rs.norm(secs[j]["from"])))
            if j != i and P:
                fa.append((P, secs[j]["m"], secs[j]["from"]))
        for j in by_from[(toks[i], rs.norm(s["to"]))]:
            P = refpt.get((toks[i], rs.norm(secs[j]["to"])))
            if j != i and P:
                fb.append((P, secs[j]["m"], secs[j]["to"]))
        nb.append({"from": fa, "to": fb})
    return nb


def confirmed_point(rep: dict, g: Graph, refs: list):
    """Надёжная точка для названия БЕЗ города: все точные совпадения отсутствуют, подходящие совпадения без города
    (после проверки соседями) образуют ровно одно место, привязка не дальше SNAP_OK_M."""
    if not refs or any(c["node"] is not None and c["cls"] in ("точное", "пересечение") for c in rep["cands"]):
        return None
    loose = []
    for c in rep["cands"]:
        if c["node"] is None or c["cls"] != "без города":
            continue
        pos = g.pos[c["node"]]
        if all(rs.dist_m(pos, P) <= NEIGH_K * D + NEIGH_ADD for P, D, _ in refs):
            loose.append(c)
    if not loose:
        return None
    reps: list = []
    for c in loose:
        q = g.pos[c["node"]]
        if all(rs.dist_m(q, x) > AMBIG_M for x in reps):
            reps.append(q)
    if len(reps) != 1 or min(c["snap"] for c in loose) > SNAP_OK_M:
        return None
    return reps[0]


def build_context(secs: list, osm: dict, idx: dict, cache: dict, cross_nodes: dict) -> dict:
    """Проход 1: надёжные точки концов (точное название, одно место). Проход 2 (дважды): названия без города,
    которые подтверждаются уже найденными соседями, тоже становятся опорами для следующих соседей."""
    ctx: dict = {"rep": {}, "refpt": {}, "nb": [], "nodeways": defaultdict(list)}
    jids = {j["id"] for j in osm["junctions"]}
    for w in osm["mt"].values():          # через какие отрезки проходит узел-развязка (чтобы не взять развязку чужой дороги)
        for n, _, _ in w["nodes"]:
            if n in jids:
                ctx["nodeways"][n].append(w)
    by_to, by_from = defaultdict(list), defaultdict(list)
    toks = [rs.road_token(s["road"])[0] for s in secs]
    keys: dict = {}
    for j, s in enumerate(secs):
        by_to[(toks[j], rs.norm(s["to"]))].append(j)
        by_from[(toks[j], rs.norm(s["from"]))].append(j)
        g = graph_for(toks[j], osm, cache)
        if not g.ways:
            continue
        for key in ("from", "to"):
            rep = get_rep(ctx, toks[j], s[key], g, osm, idx, cross_nodes)
            k = (toks[j], rs.norm(s[key]))
            keys[k] = (rep, g)
            if k not in ctx["refpt"]:
                ctx["refpt"][k] = reliable_point(rep, g)
    for _ in range(2):
        nb = _neighbours(secs, toks, ctx["refpt"], by_to, by_from)
        refs_by_key: dict = defaultdict(list)
        for i, s in enumerate(secs):
            refs_by_key[(toks[i], rs.norm(s["from"]))] += nb[i]["from"]
            refs_by_key[(toks[i], rs.norm(s["to"]))] += nb[i]["to"]
        added = False
        for k, (rep, g) in keys.items():
            if ctx["refpt"].get(k) is None:
                P = confirmed_point(rep, g, refs_by_key.get(k, []))
                if P is not None:
                    ctx["refpt"][k] = P
                    added = True
        if not added:
            break
    ctx["nb"] = _neighbours(secs, toks, ctx["refpt"], by_to, by_from)
    return ctx


def gate(rep: dict, g: Graph, refs: list, tok: str = "", nodeways: dict | None = None) -> tuple[list, list]:
    """Отбор кандидатов: место (населённый пункт) только по точному названию; каждая точка не дальше
    NEIGH_K*L+NEIGH_ADD от надёжной точки соседнего участка длиной L. Возвращает (допустимые, журнал всех)."""
    good, log = [], []
    for c in rep["cands"]:
        e = {k: c.get(k) for k in ("kind", "cls", "name", "lat", "lon", "ref", "snap", "node", "osm_id", "q")}
        e.update(gated=False, neigh_checked=0, neigh_d=None, status="", reason="")
        log.append(e)
        if c["node"] is None:
            if c["cls"] == "нет":
                e.update(status="нет в карте", reason="объекта с таким названием в OSM нет")
            else:
                e.update(status="отклонён", reason="нет рядом с дорогой (дальше предела привязки)")
            continue
        pos = g.pos[c["node"]]
        e["road_lat"], e["road_lon"] = pos
        if c["kind"] == "place" and c["cls"] not in ("точное", "без города"):
            e.update(status="отклонён", gated=True,
                     reason=f"населённый пункт допускается только по точному названию или названию без города (здесь: {c['cls']})")
            continue
        ws = (nodeways or {}).get(c.get("osm_id")) if c["kind"] == "junction" else None
        if ws and c["osm_id"] not in g.pos and all(w["ref"] and tok not in w["toks"] for w in ws):
            e.update(status="отклонён", gated=True, reason="развязка лежит на другой дороге: " + "; ".join(desc_way(w) for w in ws[:3]))
            continue
        bad = None
        for P, D, txt in refs:
            d = rs.dist_m(pos, P)
            e["neigh_checked"] += 1
            e["neigh_d"] = round(d) if e["neigh_d"] is None else min(e["neigh_d"], round(d))
            if d > NEIGH_K * D + NEIGH_ADD:
                bad = (f"в {d / 1000:.1f} км от надёжной точки «{txt}» соседнего участка, "
                       f"длина того участка {D / 1000:.2f} км (допустимо не больше {(NEIGH_K * D + NEIGH_ADD) / 1000:.1f} км)")
                break
        if bad:
            e.update(status="отклонён", gated=True, reason=bad)
            continue
        e["rank"] = rank(e)
        e["status"] = "допустим"
        good.append(e)
    good.sort(key=lambda x: x["rank"])
    return good, log


REL_ONLY_PENALTY = 0.25   # штраф (м за метр) пути по отрезкам без собственного ref дороги: путь по «чужим» отрезкам хуже


def rel_only_m(per: dict, osm: dict, tok: str) -> float:
    return sum(ln for wid, ln in per.items() if tok not in osm["all"][wid]["own_toks"])


def choose_pair(g: Graph, la: list, lb: list, m: float, osm: dict, tok: str) -> dict:
    """Выбор пары (начало, конец). Пара, у которой прямая между точками больше PAIR_K*L+PAIR_ADD, отклоняется.
    Среди остальных — лучшая по сумме: отклонение длины пути от официальной + обоснованность каждой привязки."""
    la, lb = la[:TOP_N], lb[:TOP_N]
    out: dict = {"best": None, "fallback": None, "alts": [], "rejected": [], "total": len(la) * len(lb)}
    cand, fb = [], None
    for ca in la:
        for cb in lb:
            st = rs.dist_m(g.pos[ca["node"]], g.pos[cb["node"]])
            if st > PAIR_K * m + PAIR_ADD:
                out["rejected"].append((ca, cb, st))
                continue
            res = []
            for src, dst, lab in ((ca["node"], cb["node"], "вперёд"), (cb["node"], ca["node"], "назад")):
                p = path(g, src, dst)
                if p:
                    res.append((lab, p))
            if not res:
                sc = abs(st - m) + ca["rank"] + cb["rank"]
                if fb is None or sc < fb[0]:
                    fb = (sc, ca, cb, st)
                continue
            lab, p = min(res, key=lambda x: abs(x[1][0] - m))
            cand.append((abs(p[0] - m) + ca["rank"] + cb["rank"] + REL_ONLY_PENALTY * rel_only_m(p[2], osm, tok), ca, cb, res, p[0]))
    cand.sort(key=lambda x: x[0])
    out["best"], out["fallback"] = (cand[0] if cand else None), fb
    if cand:
        _, ba, bb, _, _ = cand[0]
        pa, pb = g.pos[ba["node"]], g.pos[bb["node"]]
        for _, ca, cb, cres, d in cand[1:]:   # cres — результат поиска пути именно ЭТОЙ пары
            if abs(d - m) / m <= LEN_OK and (rs.dist_m(g.pos[ca["node"]], pa) > AMBIG_M or
                                            rs.dist_m(g.pos[cb["node"]], pb) > AMBIG_M):
                out["alts"].append((ca, cb, d, cres))
    return out


def graph_probe(sec: dict, row: dict, osm: dict, cache: dict, any_g: Graph, ctx: dict, top: int = 4) -> dict:
    """Проверка дорожного графа НЕЗАВИСИМО от успешности привязки: берём ВСЕ найденные объекты обоих концов (в том числе
    отклонённые), ищем пары, у которых прямая не превышает допустимую, и смотрим, лежат ли они в одной связной части дороги.
    Итог: причина проблемы — привязка названий или реальное отсутствие соединения дорожной сети."""
    tok = rs.road_token(sec["road"])[0]
    g = graph_for(tok, osm, cache)
    m = sec["m"]
    pts = []
    for key in ("A", "B"):
        seen, lst = set(), []
        for e in row.get(key, {}).get("log", ()):
            if e.get("node") is not None and e["node"] not in seen:
                seen.add(e["node"])
                lst.append(e)
        lst.sort(key=rank)   # десять ЛУЧШИХ (ближе к дороге, точнее название), а не первые десять по порядку журнала
        pts.append(lst)
    out = {"lines": [], "cause": "", "pairs": 0}
    if not pts[0] or not pts[1]:
        out["cause"] = "ПРИВЯЗКА: у одного из концов нет ни одного объекта рядом с дорогой, граф проверить не по чему"
        out["lines"].append("   " + out["cause"])
        return out
    combos = []
    for x in pts[0][:10]:
        for y in pts[1][:10]:
            st = rs.dist_m(g.pos[x["node"]], g.pos[y["node"]])
            combos.append((abs(st - m), st, x, y))
    combos.sort(key=lambda c: c[0])
    inside = [c for c in combos if c[1] <= PAIR_K * m + PAIR_ADD]
    out["pairs"] = len(inside)
    use = inside[:top] or combos[:2]
    connected = disconnected = 0
    for _, st, x, y in use:
        cx, cy = g.comp[x["node"]] == g.comp[y["node"]], None
        ws = lambda e: "; ".join(desc_way(g.byid[w]) for w in sorted(g.nw[e["node"]])[:3])
        L = [f'   пара: начало «{x["name"]}» id={x.get("osm_id")} {x["lat"]:.5f},{x["lon"]:.5f} (до дороги {round(x["snap"])} м, отрезок {ws(x)}) ↔ '
             f'конец «{y["name"]}» id={y.get("osm_id")} {y["lat"]:.5f},{y["lon"]:.5f} (до дороги {round(y["snap"])} м, отрезок {ws(y)}); '
             f'прямая {round(st)} м при официальной {m} м' + ("" if st <= PAIR_K * m + PAIR_ADD else " — ВНЕ допустимого")]
        if cx:
            connected += 1
            L.append("      граф дороги: обе точки в одной связной части (разрыва между ними нет)")
        else:
            gap = gap_info(g, x["node"], y["node"], osm, any_g)
            if gap and gap["dist"] <= GAP_MAX_M and gap["between"]:
                disconnected += 1
                L.append(f'      граф дороги: РАЗНЫЕ части; {gap["text"]}')
            else:
                L.append("      граф дороги: разные части, подтверждённого разрыва нет: " + (gap["text_far"] if gap else "тупиковые концы рядом не найдены"))
        out["lines"] += L
    if connected:
        out["cause"] = "ПРИВЯЗКА / НАПРАВЛЕНИЕ: между найденными объектами дорога связна, отказ вызван выбором точек или односторонним движением, а не обрывом сети"
    elif disconnected:
        out["cause"] = "СЕТЬ: все допустимые пары лежат в несвязанных частях, подтверждён обрыв дороги в OSM"
    elif inside:
        out["cause"] = "не ясно: части дороги не связаны, но подтверждённого зазора нет (концы далеко или не между точками)"
    else:
        out["cause"] = "ПРИВЯЗКА: ни одна пара найденных объектов географически не подходит под официальную длину"
    out["lines"].append("   ПРИЧИНА: " + out["cause"])
    return out


def real_alternatives(raw: list, a: dict, b: dict, g: Graph, osm: dict, tok: str):
    """Настоящие альтернативы выбранной паре. Не считается альтернативой: путь, большая часть которого идёт не по отрезкам
    с собственным ref этой дороги; вариант с «похожим» названием, когда выбрано более точное. Возвращает (годные, отброшенные)."""
    good, off = [], []
    pa, pb = g.pos[a["node"]], g.pos[b["node"]]
    for ca, cb, d, res in raw:
        lab, (dl, seq, per) = min(res, key=lambda x: abs(x[1][0] - d))
        own_m = sum(ln for wid, ln in per.items() if tok in osm["all"][wid]["own_toks"])
        refs = Counter()
        for wid, ln in per.items():
            w = osm["all"][wid]
            refs[("ref=" + (w["ref"] or "-")) + (" relation=" + ",".join(w["rel_ref"]) if w["rel_ref"] else "")] += ln
        rels = sorted({r for wid in seq for r in osm["all"][wid].get("rel_ids", ())})
        text = (f'начало «{ca["name"]}» id={ca.get("osm_id")} {ca["lat"]:.5f},{ca["lon"]:.5f} / конец «{cb["name"]}» id={cb.get("osm_id")} '
                f'{cb["lat"]:.5f},{cb["lon"]:.5f}: путь {round(d)} м; дороги на пути: '
                + "; ".join(f"{k} {v / 1000:.2f} км" for k, v in refs.most_common(3)) + f"; relation: {rels or '-'}; "
                f'сдвиг от выбранного: начало {round(rs.dist_m(g.pos[ca["node"]], pa))} м, конец {round(rs.dist_m(g.pos[cb["node"]], pb))} м; '
                "подходит потому, что длина пути в пределах ±10% и точки привязаны на этой же дороге")
        item = {"ca": ca, "cb": cb, "d": d, "text": text}
        if own_m < 0.9 * dl:
            item["why_off"] = f"только {100 * own_m / max(dl, 1):.0f}% пути идёт по отрезкам с собственным ref {tok}"
            off.append(item)
        elif ca["cls"].startswith("похожее") or cb["cls"].startswith("похожее"):
            item["why_off"] = "название только «похожее»"
            off.append(item)
        else:
            good.append(item)
    return good, off


def analyse(sec, osm, idx, cache, cross_nodes, any_g, ctx, i) -> dict:
    row = _analyse(sec, osm, idx, cache, cross_nodes, any_g, ctx, i)
    if row["verdict"] in ("НЕТ ПРИВЯЗКИ", "НЕТ ПУТИ", "РАЗРЫВ"):
        row["probe"] = graph_probe(sec, row, osm, cache, any_g, ctx)
        row["probe_cause"] = row["probe"]["cause"]
    return row


def _analyse(sec: dict, osm: dict, idx: dict, cache: dict, cross_nodes: dict, any_g: Graph, ctx: dict, i: int) -> dict:
    road, tok = sec["road"], rs.road_token(sec["road"])[0]
    m = sec["m"]
    g = graph_for(tok, osm, cache)
    row = {"road": road, "from": sec["from"], "to": sec["to"], "official_m": m, "verdict": "", "why": "",
           "found_m": None, "pct": None, "snap_a": None, "snap_b": None, "straight_m": None, "refs_on_path": "",
           "ways_in_ref_graph": len(g.ways), "geo": "", "rejected_alt": "", "path_ways": "", "path_relations": ""}
    if not g.ways:
        row.update(verdict="НЕТ ДОРОГИ", why=f"в карте нет ни одной дороги с номером {tok}")
        return row
    repA = get_rep(ctx, tok, sec["from"], g, osm, idx, cross_nodes)
    repB = get_rep(ctx, tok, sec["to"], g, osm, idx, cross_nodes)
    goodA, logA = gate(repA, g, ctx["nb"][i]["from"], tok, ctx["nodeways"])
    goodB, logB = gate(repB, g, ctx["nb"][i]["to"], tok, ctx["nodeways"])
    row["A"], row["B"] = {"log": logA}, {"log": logB}
    row["cands_checked"] = f"начало {len(logA)}, конец {len(logB)}"
    row["match_a"] = row["match_b"] = "нет"

    def rejects(log):
        return [e for e in log if e["status"] == "отклонён"]

    def set_rejected():
        row["rejected_alt"] = " | ".join(
            f'{s} «{e["name"]}» {e["lat"]:.5f},{e["lon"]:.5f}: {e["reason"]}' if e.get("lat") else f'{s} «{e["name"]}»: {e["reason"]}'
            for s, lg in (("начало", logA), ("конец", logB)) for e in rejects(lg))[:1500]

    set_rejected()
    if not goodA or not goodB:
        miss = [(k, t, lg) for k, t, gd, lg in (("начало", sec["from"], goodA, logA), ("конец", sec["to"], goodB, logB)) if not gd]
        no_obj = [x for x in miss if not any(e["gated"] for e in x[2])]
        if no_obj:
            row.update(verdict="НЕТ НАЗВАНИЯ", why="не привязалось: " + "; ".join(f"{k} «{t}»" for k, t, _ in no_obj) +
                       " (нет объекта с таким названием рядом с дорогой " + tok + ")")
        else:
            row.update(verdict="НЕТ ПРИВЯЗКИ", why="объекты с такими названиями есть, но географически не подходят: " + "; ".join(
                f"{k} «{t}»: " + "; ".join(sorted({e['reason'] for e in lg if e['gated']}))[:260] for k, t, lg in miss))
        row["any_ref"] = any_ref_try(sec, osm, idx, any_g, cross_nodes)
        return row

    pc = choose_pair(g, goodA, goodB, m, osm, tok)
    pair = pc["best"]
    res: list = []
    if pair:
        _, a, b, res, _ = pair
    elif pc["fallback"]:
        _, a, b, _ = pc["fallback"]
    else:
        for e in goodA + goodB:
            e.update(status="отклонён", gated=True, reason="пара концов: прямая между точками слишком велика для этого участка")
        row["rejected_alt"] = " | ".join(
            f'«{ca["name"]}» {ca["lat"]:.5f},{ca["lon"]:.5f} ↔ «{cb["name"]}» {cb["lat"]:.5f},{cb["lon"]:.5f}: прямая {st / 1000:.1f} км '
            f'при официальной длине {m / 1000:.2f} км (допустимо не больше {(PAIR_K * m + PAIR_ADD) / 1000:.1f} км)'
            for ca, cb, st in pc["rejected"][:6])
        row.update(verdict="НЕТ ПРИВЯЗКИ", why=f"все {pc['total']} сочетаний найденных начала и конца географически невозможны: "
                   f"прямая между ними больше {PAIR_K}*официальная длина+{int(PAIR_ADD)} м")
        row["any_ref"] = any_ref_try(sec, osm, idx, any_g, cross_nodes)
        return row

    for e in goodA + goodB:
        e["status"], e["reason"] = "допустим, не выбран", "выбрана пара с лучшей суммой: длина пути и обоснованность привязки"
    a["status"], a["reason"] = "выбран", ""
    b["status"], b["reason"] = "выбран", ""
    set_rejected()
    npairs = pc["total"]
    row["snap_a"], row["snap_b"] = round(a["snap"]), round(b["snap"])
    row["match_a"] = f'{a["kind"]}/{a["cls"]}:{a["name"]}'
    row["match_b"] = f'{b["kind"]}/{b["cls"]}:{b["name"]}'
    row["start_lat"], row["start_lon"] = round(a["road_lat"], 6), round(a["road_lon"], 6)
    row["end_lat"], row["end_lon"] = round(b["road_lat"], 6), round(b["road_lon"], 6)
    row["start_type"], row["end_type"] = a["kind"], b["kind"]
    row["start_osm_id"], row["end_osm_id"] = a.get("osm_id") or "", b.get("osm_id") or ""
    straight = rs.dist_m(g.pos[a["node"]], g.pos[b["node"]])
    row["straight_m"] = row["points_m"] = round(straight)
    own = [ctx["refpt"].get((tok, rs.norm(t))) for t in (sec["from"], sec["to"])]
    own_rel = [p is not None and rs.dist_m(g.pos[e["node"]], p) <= AMBIG_M for e, p in zip((a, b), own)]
    conf = [bool(e["neigh_checked"]) or r for e, r in zip((a, b), own_rel)]
    row["geo"] = "подтверждена" if all(conf) else "частично" if any(conf) else "не подтверждена соседями"
    alts, alts_off = real_alternatives(pc["alts"], a, b, g, osm, tok)
    row["ambig"] = "; ".join(x["text"] for x in alts[:4])
    row["alts_detail"], row["alts_off"] = alts, alts_off
    # название: точное / подтверждено географией (без города + соседи или надёжный другой конец + нет альтернатив) / не подтверждено
    for lab, e, other_rel, nconf in (("conf_a", a, own_rel[1], bool(a["neigh_checked"])), ("conf_b", b, own_rel[0], bool(b["neigh_checked"]))):
        if e["cls"] in ("точное", "пересечение"):
            row[lab] = "точное"
        elif e["cls"] == "без города" and (nconf or other_rel) and not alts:
            row[lab] = "подтверждено географией"
        else:
            row[lab] = "не подтверждено"
    far = [x for x in (("начало", a), ("конец", b)) if x[1]["snap"] > SNAP_OK_M]
    if not res:
        if g.comp[a["node"]] == g.comp[b["node"]]:
            row.update(verdict="НЕТ ПУТИ", why="кусок дороги связан, но в разрешённом направлении (односторонняя) пути нет")
        else:
            gap = gap_info(g, a["node"], b["node"], osm, any_g)
            if gap and gap["dist"] <= GAP_MAX_M and gap["between"]:
                row.update(verdict="РАЗРЫВ", why=f"начало и конец найдены, но дорога {tok} обрывается: {gap['text']}",
                           gap_lat=round(gap["lat"], 6), gap_lon=round(gap["lon"], 6), gap_m=round(gap["dist"]))
            else:
                row.update(verdict="НЕТ ПУТИ", why="начало и конец лежат на несвязанных кусках дороги " + tok + ", но подтверждённого "
                           "разрыва нет: " + (gap["text_far"] if gap else "ближайшие концы кусков не найдены"))
        row["any_ref"] = any_ref_try(sec, osm, idx, any_g, cross_nodes)
        return row

    lab, (d, seq, per) = min(res, key=lambda x: abs(x[1][0] - m))
    row["found_m"] = round(d)
    row["pct"] = round(100 * d / m, 1)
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
    row["path_ways"] = " ".join(map(str, seq[:80])) + (" …" if len(seq) > 80 else "")
    row["path_relations"] = " ".join(map(str, sorted({r for wid in seq for r in osm["all"][wid].get("rel_ids", ())})))
    row["dir"] = lab
    if npairs > 1:
        row["choice"] = f"выбрана пара из {npairs} возможных: путь ближе всего к официальной длине при обоснованной привязке"
    row["membership"] = f"свой ref={tok}: {own_m / 1000:.2f} км; только по relation {tok}: {rel_m / 1000:.2f} км"
    bad = []
    if abs(d - m) / m > LEN_OK:
        bad.append(f"длина {row['pct']}% от официальной")
    if far:
        bad.append("точка привязки далеко от дороги: " + ", ".join(f"{k} {round(x['snap'])} м" for k, x in far))
    if row["conf_a"] == "не подтверждено" or row["conf_b"] == "не подтверждено":
        bad.append(f"привязка не по точному названию и не подтверждена географией ({a['cls']}: {row['conf_a']} / {b['cls']}: {row['conf_b']})")
    if straight > PAIR_SUSPECT * m:
        bad.append(f"прямая между точками {round(straight)} м больше {PAIR_SUSPECT}*официальной длины")
    if d > 1.6 * max(straight, 1) and d > 3000:
        bad.append(f"путь в {d / max(straight, 1):.1f} раза длиннее прямой (возможен объезд)")
    if alts:
        bad.append(f"неоднозначно: есть ещё {len(alts)} географически разных варианта(ов) на этой же дороге с подходящей длиной пути")
    row["verdict"] = "ОК" if not bad else "СОМНИТЕЛЬНО"
    row["why"] = "; ".join(bad)
    if bad:
        row["any_ref"] = any_ref_try(sec, osm, idx, any_g, cross_nodes)
    return row


def gap_info(g: Graph, a: int, b: int, osm: dict, any_g: Graph | None = None):
    """Ближайшие ТУПИКОВЫЕ концы двух несвязанных кусков дороги (параллельная проезжая часть разрывом не считается)."""
    ca, cb = g.comp[a], g.comp[b]
    A = [n for n, c in g.comp.items() if c == ca and len(g.und[n]) <= 1 and rs.dist_m(g.pos[n], g.pos[a]) < 15000][:4000]
    B = [n for n, c in g.comp.items() if c == cb and len(g.und[n]) <= 1 and rs.dist_m(g.pos[n], g.pos[b]) < 15000][:4000]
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
        return None
    na, nb = best[1], best[2]
    mid = ((g.pos[na][0] + g.pos[nb][0]) / 2, (g.pos[na][1] + g.pos[nb][1]) / 2)
    wa = "; ".join(desc_way(g.byid[w]) for w in sorted(g.nw[na]))
    wb = "; ".join(desc_way(g.byid[w]) for w in sorted(g.nw[nb]))
    near = nearby_ways(osm, mid, 400)
    between = rs.dist_m(mid, g.pos[a]) + rs.dist_m(mid, g.pos[b]) <= 1.5 * rs.dist_m(g.pos[a], g.pos[b]) + 2000
    core = (f"зазор {round(best[0])} м около {mid[0]:.5f},{mid[1]:.5f}; конец одного куска: узел {na} ({g.pos[na][0]:.5f},{g.pos[na][1]:.5f}), "
            f"отрезок {wa}; конец другого: узел {nb} ({g.pos[nb][0]:.5f},{g.pos[nb][1]:.5f}), отрезок {wb}"
            + ("; узлы разные, общего узла нет" if na != nb else "") + f"; рядом другие дороги: {near or 'ничего подходящего'}")
    if any_g is not None and na in any_g.pos and nb in any_g.pos:   # есть ли стык в общем графе всех автомагистралей/трасс
        br = None
        for s_, t_ in ((na, nb), (nb, na)):
            pp = path(any_g, s_, t_, limit=3 * best[0] + 300)
            if pp:
                br = pp
                break
        if br:
            core += ("; В ОБЩЕМ ГРАФЕ СТЫК ЕСТЬ (путь " + f"{round(br[0])} м) через отрезки: "
                     + "; ".join(desc_way(osm['all'][w]) + ("" if w in g.byid else " [не входит в граф " + "этой дороги]") for w in br[1][:6]))
        else:
            core += "; в общем графе автомагистралей и трасс стыка тоже нет"
    return {"dist": best[0], "lat": mid[0], "lon": mid[1], "between": between, "text": core,
            "text_far": core + ("" if between else "; зазор лежит не между концами участка")}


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
def fmt_cand(e: dict) -> str:
    if e["status"] == "нет в карте":
        return f'   [{e["kind"]}] «{e["name"]}»: в карте не найдено'
    loc = f'{e["lat"]:.5f},{e["lon"]:.5f}' if e.get("lat") else "-"
    snap = "не привязалась к дороге" if e["snap"] is None else f'до дороги {round(e["snap"])} м'
    nd = f', от соседней опоры {e["neigh_d"]} м' if e.get("neigh_d") is not None else ""
    why = f': {e["reason"]}' if e["reason"] else ""
    return (f'   [{e["kind"]}] {e["cls"]}: «{e["name"]}» ref={e.get("ref", "")} id={e.get("osm_id")} координаты {loc}, {snap}{nd}'
            f' — {e["status"]}{why}')


def section_block(row: dict) -> list[str]:
    L = [f'--- {row["road"]}: {row["from"]}  ->  {row["to"]}',
         f'    официально {row["official_m"]} м; найдено {row["found_m"]} м ({row["pct"]}%); прямая между точками {row["straight_m"]} м; '
         f'расстояние привязки: начало {row["snap_a"]} м, конец {row["snap_b"]} м',
         f'    ВЕРДИКТ: {row["verdict"]}. {row["why"]}']
    if row.get("start_lat") is not None:
        L.append(f'    выбрано: начало {row["start_type"]} id={row["start_osm_id"]} {row["start_lat"]},{row["start_lon"]}; '
                 f'конец {row["end_type"]} id={row["end_osm_id"]} {row["end_lat"]},{row["end_lon"]}; географическая достоверность: {row["geo"]}')
    if row.get("conf_a"):
        L.append(f'    название: начало — {row["conf_a"]}, конец — {row["conf_b"]}')
    if row.get("choice"):
        L.append(f'    {row["choice"]}')
    for k, x in enumerate(row.get("alts_detail", ()), 1):
        L.append(f'    АЛЬТЕРНАТИВА {k}: {x["text"]}')
    for k, x in enumerate(row.get("alts_off", ()), 1):
        L.append(f'    не считается альтернативой ({x["why_off"]}): {x["text"][:200]}')
    if row.get("probe"):
        L.append("    ПРОВЕРКА ДОРОЖНОГО ГРАФА независимо от привязки:")
        L += ["  " + x for x in row["probe"]["lines"]]
    if row.get("refs_on_path"):
        L.append(f'    на найденном пути (граф дороги {row["road"]}): {row["refs_on_path"]}')
        L.append(f'    принадлежность дороге: {row.get("membership", "")}')
        L.append(f'    отрезки пути (way id): {row["path_ways"]}; relation: {row["path_relations"] or "-"}')
    if row.get("gap_m") is not None:
        L.append(f'    РАЗРЫВ: {row["gap_m"]} м около {row["gap_lat"]},{row["gap_lon"]}')
    if row.get("any_ref"):
        L.append(f'    СПРАВКА (общий граф всех автомагистралей, на вердикт не влияет): {row["any_ref"]}')
    for lab, key in (("начало", "A"), ("конец", "B")):
        if key in row:
            L.append(f"    {lab}: кандидаты и решение по каждому")
            L += [fmt_cand(e) for e in row[key]["log"]]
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


def segments_near(osm: dict, pt, r: float, tokens: tuple = ("S6", "S7")) -> list[str]:
    """Все исходные отрезки OSM рядом с точкой: id, тип, ref, relation, направление, концы и узлы в радиусе."""
    L = []
    for w in sorted(osm["all"].values(), key=lambda w: w["id"]):
        near = [(n, la, lo) for n, la, lo in w["nodes"] if rs.dist_m((la, lo), pt) <= r]
        if not near:
            continue
        f, l = w["nodes"][0], w["nodes"][-1]
        L.append(f'   отрезок #{w["id"]} {w["hw"]} ref={w["ref"] or "-"} name={w["name"] or "-"} oneway={w["oneway"]} '
                 f'relation ids={w.get("rel_ids") or "-"} relation ref={",".join(w["rel_ref"]) or "-"}; '
                 f'начало узел {f[0]} ({f[1]:.5f},{f[2]:.5f}) в {round(rs.dist_m((f[1], f[2]), pt))} м; '
                 f'конец узел {l[0]} ({l[1]:.5f},{l[2]:.5f}) в {round(rs.dist_m((l[1], l[2]), pt))} м; '
                 f'узлов в радиусе {len(near)}: ' + ", ".join(str(n) for n, _, _ in near[:6]))
    return L or ["   отрезков рядом нет"]


DOSSIER_IDS = (3009662301, 2971508623, 8880611211, 9633427596)


def object_dossier(osm: dict, cache: dict, rows: list[dict], ids=DOSSIER_IDS) -> list[str]:
    L = ["", "=" * 100, "ДОСЬЕ ОБЪЕКТОВ OSM (Chwarzno и три объекта Wielki Kack)", "=" * 100]
    for oid in ids:
        obj = next((dict(j, type="развязка highway=motorway_junction") for j in osm["junctions"] if j["id"] == oid), None) or \
            next((dict(p, type=f'населённый пункт place={p["kind"]}', ref="") for p in osm["places"] if p["id"] == oid), None)
        if not obj:
            L += ["", f"объект {oid}: в списках развязок и населённых пунктов этой карты не найден (нет тега name или другой тип)"]
            continue
        pt = (obj["lat"], obj["lon"])
        L += ["", f'объект {oid}: {obj["type"]}, name=«{obj["name"]}», ref={obj["ref"] or "-"}, координаты {pt[0]:.5f},{pt[1]:.5f}']
        for tok in ("S6", "S7"):
            g = graph_for(tok, osm, cache)
            n, d = g.nearest(pt, 3000)
            if n is None:
                L.append(f"   граф {tok}: ближайшая точка дороги дальше 3000 м")
            else:
                L.append(f'   граф {tok}: до дороги {round(d)} м, отрезки у точки привязки: ' +
                         "; ".join(desc_way(g.byid[w]) for w in sorted(g.nw[n])[:3]))
        L.append("   исходные отрезки OSM в радиусе 300 м:")
        L += segments_near(osm, pt, 300)
        L.append("   как его рассматривали официальные участки:")
        used = False
        for r in rows:
            for side, key in (("начало", "A"), ("конец", "B")):
                for e in r.get(key, {}).get("log", ()):
                    if e.get("osm_id") == oid:
                        used = True
                        L.append(f'     {r["road"]} {r["from"]} -> {r["to"]} ({side}, запрос «{e["q"]}»): класс {e["cls"]}, '
                                 f'{e["status"]}{": " + e["reason"] if e["reason"] else ""}')
        if not used:
            L.append("     ни один участок списка не рассматривал этот объект (название не совпало ни с одним запросом)")
    return L


def former_gap_keys(outdir: str) -> list[tuple]:
    keys = []
    for fn in sorted(os.listdir(outdir)):
        if fn.startswith("toll_diagnostics_sections_prev") and fn.endswith(".csv"):
            for r in read_csv(os.path.join(outdir, fn)):
                if r.get("verdict") == "РАЗРЫВ":
                    k = (r["road"], r["from"], r["to"], str(r.get("official_m")))
                    if k not in keys:
                        keys.append(k)
    return keys


NAMED_AMBIG = (("S3", "pyrzyce", "mysliborz"), ("A4", "godzieszow", "boleslawiec"), ("S6", "kiel", "kolobrzeg"), ("A2", "wartkowice", "emilia"))


def problems_report(rows: list[dict], outdir: str, osm: dict) -> list[str]:
    L = ["ОТЧЁТ ПО ВЫЯВЛЕННЫМ ПРОБЛЕМАМ (диагностика, ничего не менялось)", ""]
    conf = Counter((r.get("conf_a"), r.get("conf_b")) for r in rows if r.get("conf_a"))
    L += ["1. Названия: сколько участков по классу привязки (начало / конец): ", ""]
    for (a, b), n in conf.most_common():
        L.append(f"   {a} / {b}: {n}")
    geo = [r for r in rows if "подтверждено географией" in (r.get("conf_a"), r.get("conf_b"))]
    L += ["", f"   Участков, где хотя бы один конец принят по названию без города с подтверждением географией: {len(geo)}"]
    for r in geo:
        L.append(f'   {r["verdict"]:12} {r["road"]} {r["from"]} -> {r["to"]}: начало {r["conf_a"]}, конец {r["conf_b"]}; {r["why"][:160]}')
    L += ["", "=" * 100, "2. БЫВШИЕ РАЗРЫВЫ (участки, помеченные РАЗРЫВ в любом из сохранённых прежних запусков) — граф проверен независимо от привязки", "=" * 100, ""]
    keyed = {(r["road"], r["from"], r["to"], str(r["official_m"])): r for r in rows}
    fk = former_gap_keys(outdir)
    if not fk:
        L.append("   прежних файлов с разрывами нет")
    for k in fk:
        r = keyed.get(k)
        if not r:
            L += [f"--- {k[0]} {k[1]} -> {k[2]}: в текущем списке такого участка нет", ""]
            continue
        L += section_block(r)
        if r["verdict"] == "РАЗРЫВ" and r.get("gap_lat") not in (None, ""):
            L.append(f'    исходные отрезки OSM вокруг разрыва {r["gap_lat"]},{r["gap_lon"]} (радиус 200 м):')
            L += segments_near(osm, (r["gap_lat"], r["gap_lon"]), 200)
        if not r.get("probe"):
            L.append(f'    (сейчас вердикт {r["verdict"]}: граф-проверка делается для НЕТ ПРИВЯЗКИ / НЕТ ПУТИ / РАЗРЫВ)')
        L.append("")
    L += ["=" * 100, "3. НЕОДНОЗНАЧНЫЕ УЧАСТКИ (подробно по каждой альтернативе)", "=" * 100, ""]
    amb = [r for r in rows if r.get("alts_detail")]
    amb.sort(key=lambda r: not any(r["road"] == rd and k1 in rs.norm(r["from"]) and k2 in rs.norm(r["to"]) for rd, k1, k2 in NAMED_AMBIG))
    L.append(f"   всего участков с настоящей неоднозначностью: {len(amb)}")
    for rd, k1, k2 in NAMED_AMBIG:
        if not any(r["road"] == rd and k1 in rs.norm(r["from"]) and k2 in rs.norm(r["to"]) for r in rows):
            L.append(f"   {rd} «{k1}» -> «{k2}»: в списке не найден")
    L.append("")
    for r in amb:
        L += section_block(r) + [""]
    off = [r for r in rows if r.get("alts_off") and not r.get("alts_detail")]
    L += [f"   Варианты, отброшенные как НЕ альтернативы (другая дорога / «похожее» название), участков: {len(off)}"]
    for r in off[:60]:
        L.append(f'   {r["road"]} {r["from"]} -> {r["to"]}: ' + "; ".join(x["why_off"] for x in r["alts_off"][:2]))
    return L


def backup_old(outdir: str, name: str) -> str | None:
    """Сохраняет прежний файл под новым именем (prev, prev2, prev3 ...), ничего не затирая. Возвращает путь копии."""
    import shutil
    cur = os.path.join(outdir, name)
    if not os.path.exists(cur):
        return None
    stem, ext = os.path.splitext(name)
    k, last = 1, None
    while True:
        cand = os.path.join(outdir, f"{stem}_prev{'' if k == 1 else k}{ext}")
        if not os.path.exists(cand):
            break
        last, k = cand, k + 1
    if last and open(last, "rb").read() == open(cur, "rb").read():
        return last
    shutil.copyfile(cur, cand)
    return cand


CHECKLIST = [  # (дорога, часть названия начала, часть названия конца) из задания по Гданьску/Гдыне
    ("S6", "szadol", "kowale"), ("S6", "karczem", "szadol"), ("S6", "owczarn", "lotnisko"), ("S6", "wielki kack", "osowa"),
    ("S6", "lotnisko", "karczem"), ("S6", "osowa", "owczarn"), ("S6", "kowale", "poludnie"), ("S6", "poludnie", "poludnie"),
    ("S6", "straszyn", "rusocin"), ("S6", "rdest", "wielki kack"), ("S6", "chwaszczyno", "rdest"),
    ("S7", "468", "port"), ("S7", "port", "chwarzno"), ("S7", "chwarzno", "wielki kack"), ("S7", "chwaszczyno", "miszewo")]

COLS = ["road", "from", "to", "official_m", "found_m", "pct", "straight_m", "snap_a", "snap_b", "match_a", "match_b",
        "refs_on_path", "membership", "verdict", "why", "any_ref",
        # добавлено: география и объяснения
        "start_lat", "start_lon", "end_lat", "end_lon", "start_type", "end_type", "start_osm_id", "end_osm_id",
        "points_m", "conf_a", "conf_b", "probe_cause", "ambig", "cands_checked", "rejected_alt", "path_ways", "path_relations", "gap_lat", "gap_lon", "gap_m", "geo"]


STATUS_PRIO = {"выбран": 3, "допустим, не выбран": 2, "допустим": 2, "отклонён": 1, "нет в карте": 0}


def junction_rows(rows: list) -> list[list]:
    """Одна строка на (дорога, запрос, объект). Если объект в одном участке отклонён, а в другом выбран, итоговый статус —
    лучший из них, а причины остальных сохраняются в поле reason."""
    seen: dict = {}
    for r in rows:
        for key in ("A", "B"):
            for e in r.get(key, {}).get("log", ()):
                if e["kind"] != "junction":
                    continue
                k = (r["road"], e["q"], e.get("osm_id"), e["name"])
                where = f'{r["from"]} -> {r["to"]}'
                rec = {"prio": STATUS_PRIO.get(e["status"], 0), "status": e["status"], "reason": e["reason"],
                       "snap": "" if e["snap"] is None else round(e["snap"]), "nd": "" if e.get("neigh_d") is None else e["neigh_d"],
                       "where": where, "e": e}
                if k not in seen:
                    seen[k] = {"best": rec, "others": []}
                    continue
                cur = seen[k]
                if rec["prio"] > cur["best"]["prio"]:
                    cur["others"].append(cur["best"])
                    cur["best"] = rec
                else:
                    cur["others"].append(rec)
    out = []
    for k, v in seen.items():
        b, e = v["best"], v["best"]["e"]
        extra = []
        for o in v["others"]:
            t = f'{o["status"]} ({o["where"]})' + (f': {o["reason"]}' if o["reason"] and o["status"] != b["status"] else "")
            if t not in extra:
                extra.append(t)
        reason = b["reason"] + (f' [в других участках: {"; ".join(extra[:3])}]' if extra and any(
            o["status"] != b["status"] for o in v["others"]) else "")
        out.append([e["q"], e["cls"], e["name"] if e.get("lat") else "", e.get("ref", "") if e.get("lat") else "",
                    f'{e["lat"]:.5f}' if e.get("lat") else "", f'{e["lon"]:.5f}' if e.get("lat") else "", k[0],
                    e.get("osm_id") or "", b["snap"], b["nd"], "да" if b["status"] == "выбран" else "нет", b["status"], reason])
    return out


def read_csv(path: str) -> list[dict]:
    try:
        with open(path, encoding="utf-8-sig") as f:
            return list(csv.DictReader(f, delimiter=";"))
    except OSError:
        return []


def changes_report(old: list[dict], rows: list[dict]) -> list[str]:
    L = ["СРАВНЕНИЕ С ПРЕДЫДУЩИМ ЗАПУСКОМ (самая свежая копия toll_diagnostics_sections_prev*.csv)", ""]
    if not old:
        return L + ["Предыдущего файла нет, сравнивать не с чем."]
    key = lambda r: (r["road"], r["from"], r["to"], str(r.get("official_m") or r.get("m")))
    oldm = {key(r): r for r in old}
    trans = Counter()
    ch = []
    for r in rows:
        o = oldm.get(key(r))
        if not o:
            continue
        trans[(o["verdict"], r["verdict"])] += 1
        if o["verdict"] != r["verdict"] or o.get("match_a") != r["match_a"] or o.get("match_b") != r["match_b"]:
            ch.append((o, r))
    L.append("Переходы вердиктов (было -> стало: участков):")
    for (a, b), n in sorted(trans.items(), key=lambda x: -x[1]):
        L.append(f"  {a:13} -> {b:13} {n}")
    L += ["", "Участки, где изменился вердикт или привязка концов:", ""]
    for o, r in sorted(ch, key=lambda x: -int(x[1]["official_m"])):
        L.append(f'{r["road"]} {r["from"]} -> {r["to"]} ({r["official_m"]} м): {o["verdict"]} -> {r["verdict"]}')
        for lab, k in (("начало", "match_a"), ("конец", "match_b")):
            if o.get(k) != r[k]:
                L.append(f'    {lab}: было «{o.get(k)}», стало «{r[k]}»')
        if r["verdict"] != "ОК":
            L.append(f'    причина сейчас: {r["why"][:300]}')
    return L


def checklist_report(rows: list[dict]) -> list[str]:
    L = ["", "=" * 100, "ПРОВЕРОЧНЫЙ СПИСОК ПО ЗАДАНИЮ (S6 / S7, Гданьск и Гдыня)", "=" * 100, ""]
    for road, k1, k2 in CHECKLIST:
        hits = [r for r in rows if r["road"] == road and k1 in rs.norm(r["from"]) and k2 in rs.norm(r["to"])]
        hits = hits or [r for r in rows if r["road"] == road and k2 in rs.norm(r["from"]) and k1 in rs.norm(r["to"])]
        if not hits:
            L.append(f"{road} «{k1}» -> «{k2}»: в официальном списке такого участка не найдено")
            continue
        for r in hits:
            L += section_block(r) + [""]
    return L


def gdansk_report(rows: list[dict], secs: list, osm: dict, idx: dict, cache: dict) -> list[str]:
    L = ["ГДАНЬСК / ГДЫНЯ: ОТДЕЛЬНЫЙ ОТЧЁТ (ничего не менялось)", ""]
    L += checklist_report(rows)
    L += ["=" * 100, "ВСЕ ОСТАЛЬНЫЕ УЧАСТКИ СПИСКА В РАЙОНЕ", "=" * 100, ""]
    for r in rows:
        txt = rs.norm(r["from"] + " " + r["to"])
        if r["road"] in ("S6", "S7", "A1", "S1") and any(w in txt for w in TRICITY_WORDS):
            L += section_block(r) + [""]
    L += ["", "=" * 100, "ИСХОДНЫЕ ОТРЕЗКИ OSM ВОКРУГ ИЗВЕСТНЫХ ЗАЗОРОВ В ГДЫНЕ", "=" * 100]
    for pt in ((54.543047, 18.455681), (54.53142, 18.45428)):
        L += ["", f"точка {pt[0]},{pt[1]}, радиус 200 м:"] + segments_near(osm, pt, 200)
    L += object_dossier(osm, cache, rows)
    L += tricity_inventory(osm)
    L += ["", "ЧЕЙ НОМЕР У Gdynia Port – Chwarzno – Wielki Kack (по пути, найденному по любым дорогам):"]
    for r in rows:
        t = rs.norm(r["from"] + r["to"])
        if r["road"] in ("S6", "S7") and ("chwarzno" in t or "gdynia port" in t or "wielki kack" in t):
            L.append(f'  {r["road"]} {r["from"]} -> {r["to"]}: {r.get("any_ref") or r.get("refs_on_path") or "см. блок выше"}')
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
    ctx = build_context(secs, osm, idx, cache, cross_nodes)
    rows = []
    for i, s in enumerate(secs):
        rows.append(analyse(s, osm, idx, cache, cross_nodes, any_g, ctx, i))
        if (i + 1) % 100 == 0:
            print(f"  разобрано {i + 1} из {len(secs)}")

    os.makedirs(outdir, exist_ok=True)
    cur = os.path.join(outdir, "toll_diagnostics_sections.csv")
    prevfile = backup_old(outdir, "toll_diagnostics_sections.csv")
    backup_old(outdir, "toll_diagnostics_junctions.csv")
    old = read_csv(prevfile) if prevfile else []
    with open(cur, "w", encoding="utf-8-sig", newline="") as f:
        wr = csv.writer(f, delimiter=";")
        wr.writerow(COLS)
        for r in rows:
            wr.writerow([r.get(c, "") if r.get(c) is not None else "" for c in COLS])
    with open(os.path.join(outdir, "toll_diagnostics_junctions.csv"), "w", encoding="utf-8-sig", newline="") as f:
        wr = csv.writer(f, delimiter=";")
        wr.writerow(["official_name", "match_class", "osm_name", "osm_ref", "lat", "lon", "road", "osm_id",
                     "dist_to_road_m", "dist_to_neighbour_m", "chosen", "status", "reason"])
        wr.writerows(junction_rows(rows))

    tot = sum(r["official_m"] for r in rows)
    cnt = Counter(r["verdict"] for r in rows)
    km: Counter = Counter()
    for r in rows:
        km[r["verdict"]] += r["official_m"]
    L = ["ДИАГНОСТИКА СОПОСТАВЛЕНИЯ УЧАСТКОВ e-TOLL С КАРТОЙ OSM (ничего не менялось)", "",
         f"Участков в официальном списке: {len(rows)}, всего {tot / 1000:.1f} км", "", "Итог по вердиктам (участков / км):"]
    for k in ("ОК", "СОМНИТЕЛЬНО", "РАЗРЫВ", "НЕТ ПУТИ", "НЕТ ПРИВЯЗКИ", "НЕТ НАЗВАНИЯ", "НЕТ ДОРОГИ"):
        L.append(f"  {k:14} {cnt.get(k, 0):5} участков  {km.get(k, 0) / 1000:8.1f} км")
    L += ["", "ОК = найден путь, длина в пределах ±10% от официальной, оба конца привязаны по точному названию не дальше "
          f"{int(SNAP_OK_M)} м от дороги, точки согласуются с соседними участками, другого подходящего варианта нет.",
          "НЕТ ПРИВЯЗКИ = объекты с такими названиями есть, но географически не подходят (слишком далеко от соседних участков "
          "или друг от друга). РАЗРЫВ = в карте подтверждён обрыв дороги (тупиковые концы с двух сторон). Всё остальное требует проверки.", "",
          "Подробно по Гданьску и Гдыне: toll_diagnostics_gdansk_gdynia.txt. Проблемы (бывшие разрывы, неоднозначности): toll_diagnostics_problems.txt. Сравнение с прошлым запуском: toll_diagnostics_changes.txt.", "",
          "=" * 100, "ТАБЛИЦА ПРОБЛЕМНЫХ УЧАСТКОВ ПО ВСЕЙ ПОЛЬШЕ (по убыванию длины)", "=" * 100]
    for r in sorted((r for r in rows if r["verdict"] != "ОК"), key=lambda r: -r["official_m"]):
        pct = f'{r["pct"]}%' if r["pct"] is not None else "-"
        L.append(f'{r["verdict"]:12} {r["road"]:5} {r["official_m"]:6} м найдено {str(r["found_m"]):>6} ({pct:>6}) | '
                 f'{r["from"][:34]} -> {r["to"][:34]} | {r["why"][:230]}')
    L += ["", "=" * 100, "ПРОБЛЕМЫ КАРТЫ OSM, КОТОРЫЕ ПРОГРАММОЙ НЕ ИСПРАВИТЬ (нужна правка карты или ручной разбор)", "=" * 100]
    for r in rows:
        if r["verdict"] == "РАЗРЫВ":
            L.append(f'  обрыв дороги {r["road"]} ({r["from"]} -> {r["to"]}): {r["gap_m"]} м около {r["gap_lat"]},{r["gap_lon"]}')
    for r in rows:
        if r["verdict"] == "НЕТ НАЗВАНИЯ":
            L.append(f'  нет названия в OSM {r["road"]} ({r["from"]} -> {r["to"]}): {r["why"][:200]}')
    for r in rows:
        if r.get("ambig"):
            L.append(f'  неоднозначные дубли {r["road"]} ({r["from"]} -> {r["to"]}): {r["ambig"][:300]}')
    text = "\n".join(L)
    with open(os.path.join(outdir, "toll_diagnostics.txt"), "w", encoding="utf-8") as f:
        f.write(text)
    with open(os.path.join(outdir, "toll_diagnostics_gdansk_gdynia.txt"), "w", encoding="utf-8") as f:
        f.write("\n".join(gdansk_report(rows, secs, osm, idx, cache)))
    with open(os.path.join(outdir, "toll_diagnostics_problems.txt"), "w", encoding="utf-8") as f:
        f.write("\n".join(problems_report(rows, outdir, osm)))
    with open(os.path.join(outdir, "toll_diagnostics_changes.txt"), "w", encoding="utf-8") as f:
        f.write("\n".join(changes_report(old, rows)))
    print("\n".join(L[:16]))
    print(f"\nПодробный отчёт: {os.path.join(outdir, 'toll_diagnostics.txt')} ({len(text) // 1024} КБ)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
