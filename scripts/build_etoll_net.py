#!/usr/bin/env python3
"""Собирает сеть платных дорог e-TOLL для навигатора из siatka_drog.json и официального списка ITD.

Запуск: python scripts/build_etoll_net.py siatka_drog.json
Пишет api/app/etoll_net.json.gz. Все линии файла считаются платными. Названия участков берутся из ITD:
в самом файле их нет, поэтому участок подбирается к линии по длине и по стыкам с соседними участками.
"""
from __future__ import annotations

import collections
import gzip
import json
import math
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OFFICIAL = ROOT / "official" / "itd" / "official_toll_sections.json"
OUT = ROOT / "api" / "app" / "etoll_net.json.gz"
SIMPLIFY_M, JOIN_M, BEAM_MARGIN = 3.0, 400.0, 0.6


def dist(a, b) -> float:  # точки [lon, lat]
    return math.hypot((a[0] - b[0]) * math.cos(math.radians(a[1])), a[1] - b[1]) * 111320


def length(c) -> float:
    return sum(dist(a, b) for a, b in zip(c, c[1:]))


def simplify(pts, tol=SIMPLIFY_M):
    """Дуглас-Пекер, концы сохраняются."""
    if len(pts) < 3:
        return pts
    k = math.cos(math.radians(pts[0][1])) * 111320
    xy = [(p[0] * k, p[1] * 111320) for p in pts]
    keep, stack = {0, len(pts) - 1}, [(0, len(pts) - 1)]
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
    return [pts[i] for i in sorted(keep)]


def pair_lines(L, E):
    """Две проезжие части одного участка: концы переставлены местами, длины близки."""
    grid = collections.defaultdict(list)
    for i, (a, _) in enumerate(E):
        grid[(int(a[0] * 50), int(a[1] * 50))].append(i)
    cands = []
    for i, (a, b) in enumerate(E):
        x, y = int(b[0] * 50), int(b[1] * 50)
        for j in (j for dx in (-1, 0, 1) for dy in (-1, 0, 1) for j in grid.get((x + dx, y + dy), ())):
            if j > i:
                d = max(dist(a, E[j][1]), dist(b, E[j][0]))
                r = abs(L[i] - L[j])
                if d < 600 and r < max(250, 0.08 * L[i]):
                    cands.append((d + r, i, j))
    used, pairs = set(), []
    for _, i, j in sorted(cands):
        if i not in used and j not in used:
            used |= {i, j}
            pairs.append((i, j))
    return [((L[i] + L[j]) / 2, E[i][0], E[i][1], (i, j)) for i, j in pairs] + \
           [(L[k], E[k][0], E[k][1], (k,)) for k in range(len(L)) if k not in used]


def make_nodes(edges):
    nodes, grid = [], collections.defaultdict(list)

    def node(p):
        x, y = int(p[0] * 100), int(p[1] * 100)
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for n in grid.get((x + dx, y + dy), ()):
                    if dist(p, nodes[n]) < JOIN_M:
                        return n
        nodes.append(p)
        grid[(x, y)].append(len(nodes) - 1)
        return len(nodes) - 1
    return [(node(a), node(b)) for _, a, b, _ in edges]


def assign(off, edges, ends_nodes, reverse: bool, beam_width: int, skip: float):
    """Подбор линии каждому участку: соседние по названию участки должны сходиться в одной точке."""
    def nm(x):
        return re.sub(r"\s+", " ", x.lower().replace("węzeł", "")).strip()

    def tol(x):
        return max(250, 0.08 * x)
    ends = [(nm(s["start_point"]), nm(s["end_point"])) for s in off]
    dom = [sorted((e for e in range(len(edges)) if abs(edges[e][0] - s["length_m"]) <= tol(s["length_m"])),
                  key=lambda e: abs(edges[e][0] - s["length_m"])) for s in off]
    byname = collections.defaultdict(list)
    for i, (a, b) in enumerate(ends):
        byname[a].append(i)
        byname[b].append(i)
    nb = [set() for _ in off]
    for v in byname.values():
        for i in v:
            nb[i].update(x for x in v if x != i)
    seen, comps = set(), []
    for i in range(len(off)):
        if i not in seen:
            q = [i]
            seen.add(i)
            for x in q:
                for y in sorted(nb[x]):
                    if y not in seen:
                        seen.add(y)
                        q.append(y)
            comps.append(q)

    def extend(st, i):
        cost, used, names, asg = st
        a, b = ends[i]
        ln = off[i]["length_m"]
        out = [(cost + skip, used, names, asg + (None,))]
        for e in dom[i]:
            if e in used:
                continue
            u, v = ends_nodes[e]
            for x, y in ((u, v), (v, u)):
                if names.get(a, x) != x or names.get(b, y) != y:
                    continue
                nn = names if a in names and b in names else {**names, a: x, b: y}
                out.append((cost + abs(edges[e][0] - ln) / tol(ln), used | {e}, nn, asg + (e,)))
                if u == v:
                    break
        return out

    res = {}
    for c in sorted(comps, key=len, reverse=True):
        order = c[::-1] if reverse else c
        beam = [(0.0, frozenset(), {}, ())]
        for i in order:
            nxt = sorted((x for st in beam for x in extend(st, i)), key=lambda t: t[0])
            beam, keys = [], set()
            for t in nxt:
                k = (t[1], frozenset(t[2].items()))
                if k not in keys:
                    keys.add(k)
                    beam.append(t)
                    if len(beam) >= beam_width:
                        break
        best = beam[0]
        close = [t for t in beam if t[0] - best[0] < BEAM_MARGIN]
        pos = {i: k for k, i in enumerate(order)}
        for i, k in pos.items():
            e = best[3][k]
            if e is not None:
                res[i] = (e, all(t[3][k] == e for t in close), any(j in pos and best[3][pos[j]] is not None for j in nb[i]), len(c))
    return res


def far_from_own_road(off, edges, res, ok) -> set:
    bad = set()
    for i in ok:
        road = off[i]["road_number"]
        mine = edges[res[i][0]][1:3]
        others = [p for j in res if j != i and off[j]["road_number"] == road for p in edges[res[j][0]][1:3]]
        if others and min(dist(a, b) for a in mine for b in others) > 15000:
            bad.add(i)
    return bad


def build(features: list, off: list) -> dict:
    coords = [[p[:2] for p in f["geometry"]["coordinates"]] for f in features]
    L = [length(c) for c in coords]
    E = [(c[0], c[-1]) for c in coords]
    edges = pair_lines(L, E)
    en = make_nodes(edges)
    one = assign(off, edges, en, False, 600, 1.6)
    two = assign(off, edges, en, True, 900, 2.2)
    reused = collections.Counter(v[0] for v in one.values())
    far = far_from_own_road(off, edges, one, list(one))
    owner, certain = {}, {}
    for i, (e, stable, linked, comp) in one.items():
        same = i in two and sorted(edges[two[i][0]][3]) == sorted(edges[e][3])
        if not same or i in far:  # сомнительное название не приписываем: линия остаётся платной, но без названия
            continue
        ln = off[i]["length_m"]
        sure = (stable and linked and reused[e] == 1 and comp >= 3 and len(edges[e][3]) == 2
                and abs(edges[e][0] - ln) <= max(120, 0.03 * ln))
        for k in edges[e][3]:
            if k not in owner or sure and not certain[k]:
                owner[k], certain[k] = i, sure

    cat = {k: "GPG" if off[i]["road_category"] == "G" else "AS" for k, i in owner.items()}
    at = collections.defaultdict(list)
    for (u, v), edge in zip(en, edges):
        for k in edge[3]:
            at[u].append(k)
            at[v].append(k)
    of = {k: (u, v) for (u, v), edge in zip(en, edges) for k in edge[3]}
    changed = True
    while changed:  # линии без названия берут категорию у соседних
        changed = False
        for k in range(len(coords)):
            if k not in cat:
                near = collections.Counter(cat[j] for n in of[k] for j in at[n] if j in cat)
                if near:
                    cat[k], changed = near.most_common(1)[0][0], True

    lines = []
    for k, c in enumerate(coords):
        rec = {"c": cat.get(k, "GPG"), "p": [[round(p[1], 5), round(p[0], 5)] for p in simplify(c)]}
        if k in owner:
            s = off[owner[k]]
            rec |= {"id": s["section_id"], "road": s["road_number"], "kind": s["road_category"], "name": s["name_as_in_source"],
                    "m": s["length_m"], "sure": certain[k]}
        lines.append(rec)
    return {"source": "siatka_drog.json", "edition": "2026-02-01", "lines": lines}


def main(argv=None) -> int:
    a = argv if argv is not None else sys.argv[1:]
    if not a:
        print(__doc__)
        return 2
    features = json.loads(Path(a[0]).read_text("utf-8"))["features"]
    off = json.loads(OFFICIAL.read_text("utf-8"))["editions"][0]["sections"]
    net = build(features, off)
    OUT.write_bytes(gzip.compress(json.dumps(net, ensure_ascii=False, separators=(",", ":")).encode("utf-8"), 9, mtime=0))
    named = {x["id"] for x in net["lines"] if "id" in x}
    sure = {x["id"] for x in net["lines"] if x.get("sure")}
    print(f"Линий: {len(net['lines'])}; участков ITD с линией: {len(named)} из {len(off)}, из них надёжно {len(sure)}; "
          f"линий без названия: {sum('id' not in x for x in net['lines'])}; файл {OUT.stat().st_size // 1024} КБ")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
