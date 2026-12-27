#!/usr/bin/env python3
"""Сопоставление 1037 официальных участков e-TOLL (ITD) с OpenStreetMap.

Читает: ../itd/official_toll_sections.json (единственный источник официальных данных, только чтение) и выгрузку OSM (.pbf).
Пишет только: osm_matching.json и reports/ рядом с этим файлом (или в папку из второго аргумента).
Чтение карты и привязка названий берутся из scripts/diagnose_toll_sections.py (используется как библиотека, не меняется).

Запуск: python official/matching/match_osm.py poland-latest.osm.pbf [папка_результата]
"""
from __future__ import annotations

import csv
import hashlib
import heapq
import json
import os
import sys
from collections import Counter, defaultdict
from datetime import date

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import diagnose_toll_sections as dg  # noqa: E402
import resolve_toll_sections as rs  # noqa: E402

OFFICIAL = os.path.join(ROOT, "official", "itd", "official_toll_sections.json")
LEN_TOL = 0.10          # длина геометрии в каждом направлении: в пределах ±10% официальной
END_RADIUS = 400.0      # где искать начало/конец проезжей части вокруг точки привязки
SEQ_GAP_M = 800.0       # конец участка и начало следующего не должны расходиться дальше
OVERLAP_SHARE = 0.30    # общая часть двух участков (доля более короткого), выше которой это подозрение на двойной учёт
OWN_REF_SHARE = 0.90    # доля пути по отрезкам с собственным номером дороги
GAP_LIMIT_M = 20000.0     # дальше этого соседние по списку участки не считаются разделёнными бесплатным промежутком
STATUSES = ("MATCHED", "PARTIAL", "AMBIGUOUS", "REVIEW", "UNMATCHED")


def file_sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def extract_info(pbf: str) -> dict:
    import osmium
    stamp = None
    try:
        with osmium.io.Reader(pbf, osmium.osm.NOTHING) as r:
            stamp = r.header().get("osmosis_replication_timestamp") or None
    except Exception:  # в заголовке метки может не быть
        stamp = None
    return {"source": "OpenStreetMap, выгрузка " + os.path.basename(pbf), "file": os.path.basename(pbf),
            "size_bytes": os.path.getsize(pbf), "sha256": file_sha256(pbf), "data_timestamp": stamp,
            "file_obtained": date.fromtimestamp(os.path.getmtime(pbf)).isoformat()}


def near_nodes(g, node: int, radius: float = END_RADIUS) -> dict[int, float]:
    p = g.pos[node]
    cx, cy = int(p[0] * 100), int(p[1] * 100)
    out = {}
    for dx in (-1, 0, 1):
        for dy in (-1, 0, 1):
            for n in g.grid.get((cx + dx, cy + dy), ()):
                d = rs.dist_m(p, g.pos[n])
                if d <= radius:
                    out[n] = d
    out[node] = 0.0
    return out


def route(g, a: int, b: int, limit: float):
    """Путь по направлениям движения от окрестности точки a до окрестности точки b. Концы выбираются как можно ближе к
    точкам (удаление от точки стоит вдвое). Возвращает (длина, [узлы], [way id каждого ребра]) или None."""
    src, dst = near_nodes(g, a), near_nodes(g, b)
    heap = [(2 * d, 0.0, n, n) for n, d in src.items()]
    heapq.heapify(heap)
    best = {n: 2 * d for n, d in src.items()}
    prev: dict[int, tuple[int, int]] = {}
    done = None
    while heap:
        cost, length, u, origin = heapq.heappop(heap)
        if done and cost >= done[0]:
            break
        if cost > best.get(u, 1e18) or length > limit:
            continue
        if u in dst and length > 0:
            total = cost + 2 * dst[u]
            if not done or total < done[0]:
                done = (total, length, u)
        for v, w, wid in g.adj.get(u, ()):
            nc = cost + w
            if nc < best.get(v, 1e18):
                best[v] = nc
                prev[v] = (u, wid)
                heapq.heappush(heap, (nc, length + w, v, origin))
    if not done:
        return None
    nodes, ways, cur = [done[2]], [], done[2]
    while cur in prev:
        cur, wid = prev[cur]
        nodes.append(cur)
        ways.append(wid)
    return done[1], nodes[::-1], ways[::-1]


def direction_record(g, osm: dict, label: str, found, official_m: int, tok: str) -> dict:
    length, nodes, ways = found
    own = sum(rs.dist_m(g.pos[u], g.pos[v]) for u, v, w in zip(nodes, nodes[1:], ways) if tok in osm["all"][w]["own_toks"])
    seq = [w for i, w in enumerate(ways) if i == 0 or w != ways[i - 1]]
    return {"direction": label, "way_ids": seq,
            "relation_ids": sorted({r for w in seq for r in osm["all"][w].get("rel_ids", ())}),
            "found_length_m": round(length), "length_ratio": round(length / official_m, 3),
            "own_ref_share": round(own / length, 3) if length else 0.0,
            "coordinates": [[round(g.pos[n][0], 6), round(g.pos[n][1], 6)] for n in nodes]}


def chosen_entry(row: dict, side: str):
    return next((e for e in row.get(side, {}).get("log", ()) if e["status"] == "выбран"), None)


def point_record(g, e: dict | None, conf: str | None) -> dict | None:
    if not e:
        return None
    tags = {"ref": e.get("ref") or ""}
    if e["kind"] == "junction":
        tags["highway"] = "motorway_junction"
    elif e["kind"] == "place":
        tags["place"] = "*"
    lat, lon = g.pos[e["node"]]
    return {"osm_objects": [{"type": "node", "id": e["osm_id"], "name": e["name"], "tags": tags}],
            "lat": round(lat, 6), "lon": round(lon, 6), "distance_to_official_point_m": round(e["snap"]),
            "method": f'{e["kind"]}: {e["cls"]}' + (f", {conf}" if conf else ""),
            "confidence": "high" if conf == "точное" and e["snap"] <= dg.SNAP_OK_M else
            "medium" if conf in ("точное", "подтверждено географией") else "low"}


def match_one(sec: dict, row: dict, osm: dict, cache: dict) -> dict:
    """Переводит результат анализа участка в запись сопоставления. Ничего не угадывает: всё неполное и спорное
    получает статус не MATCHED."""
    tok = rs.road_token(sec["road"])[0]
    g = dg.graph_for(tok, osm, cache)
    ea, eb = chosen_entry(row, "A"), chosen_entry(row, "B")
    rec = {"status": "UNMATCHED", "failure_reason": None, "reasons": [], "method": "official-name anchors + directed road graph",
           "confidence": "none", "start": point_record(g, ea, row.get("conf_a")), "end": point_record(g, eb, row.get("conf_b")),
           "geometry": None, "alternatives": [x["text"] for x in row.get("alts_detail", ())][:6],
           "checks": {"road_number": False, "both_directions": False, "length": False, "endpoints": False,
                      "continuity": False, "sequence": None, "no_overlap": None}}
    why = row.get("why") or ""
    if row["verdict"] not in ("ОК", "СОМНИТЕЛЬНО") or not (ea and eb):
        rec["failure_reason"] = f'{row["verdict"]}: {why}'
        rec["reasons"] = [rec["failure_reason"]]
        if row.get("gap_lat") not in (None, ""):
            rec["gap"] = {"lat": row["gap_lat"], "lon": row["gap_lon"], "length_m": row["gap_m"]}
        return rec

    m = sec["m"]
    dirs = []
    for label, a, b in (("A->B", ea["node"], eb["node"]), ("B->A", eb["node"], ea["node"])):
        found = route(g, a, b, limit=1.6 * m + 2000)
        if found:
            dirs.append(direction_record(g, osm, label, found, m, tok))
    good = [d for d in dirs if abs(d["found_length_m"] - m) / m <= LEN_TOL]
    keep = good or dirs
    if not keep:
        rec["failure_reason"] = "точки найдены, но пути по направлениям движения между ними нет"
        rec["reasons"] = [rec["failure_reason"]] + ([why] if why else [])
        return rec
    main = min(keep, key=lambda d: abs(d["found_length_m"] - m))
    # Правило расстояний: внутри платного участка из достоверных значений берётся максимальное. Достоверное = путь идёт по
    # своему номеру дороги и не длиннее официальной длины более чем на допуск (иначе это объезд). Официальная длина не меняется.
    reliable = [d for d in keep if d["own_ref_share"] >= OWN_REF_SHARE and d["found_length_m"] <= m * (1 + LEN_TOL)]
    rec["geometry"] = {"way_ids": sorted({w for d in keep for w in d["way_ids"]}),
                       "relation_ids": sorted({r for d in keep for r in d["relation_ids"]}),
                       "found_length_m": max(d["found_length_m"] for d in reliable) if reliable else main["found_length_m"],
                       "length_rule": "максимум из достоверных" if reliable else "нет достоверных значений: ближайшее к официальной",
                       "directions": keep}
    anchors_ok = all(row.get(k) in ("точное", "подтверждено географией") for k in ("conf_a", "conf_b")) and \
        max(ea["snap"], eb["snap"]) <= dg.SNAP_OK_M
    ch = rec["checks"]
    ch.update(road_number=all(d["own_ref_share"] >= OWN_REF_SHARE for d in keep), both_directions=len(good) == 2,
              length=bool(good), endpoints=anchors_ok, continuity=True)
    reasons = []
    if why:
        reasons.append(why)
    if not ch["both_directions"]:
        reasons.append("по направлениям: " + (", ".join(f'{d["direction"]} {d["found_length_m"]} м' for d in dirs) or "нет пути")
                       + (f"; найдено только {len(dirs)} из 2" if len(dirs) < 2 else "") + f"; официально {m} м")
    if not ch["road_number"]:
        reasons.append(f"меньше {int(OWN_REF_SHARE * 100)}% пути идёт по отрезкам с номером {tok}")

    if rec["alternatives"]:
        status = "AMBIGUOUS"
    elif not anchors_ok or not ch["road_number"]:
        status = "REVIEW"
    elif not good:
        status = "PARTIAL" if main["found_length_m"] < m * (1 - LEN_TOL) else "REVIEW"
    elif len(good) < 2:
        status = "PARTIAL"
    elif row["verdict"] == "ОК":
        status = "MATCHED"
    else:
        status = "REVIEW"
    rec["status"] = status
    rec["reasons"] = reasons
    if status == "MATCHED":
        rec["confidence"] = "high" if row.get("geo") == "подтверждена" and rec["start"]["confidence"] == "high" \
            and rec["end"]["confidence"] == "high" else "medium"
        rec["reasons"] = [f'оба направления в пределах ±{int(LEN_TOL * 100)}% длины; концы: {row["conf_a"]} / {row["conf_b"]}; '
                          f'география: {row.get("geo")}']
    else:
        rec["confidence"] = "low"
        rec["failure_reason"] = "; ".join(reasons) or "требует проверки"
    return rec


def demote(rec: dict, reason: str) -> None:
    if rec["status"] == "MATCHED":
        rec["status"], rec["confidence"], rec["reasons"] = "REVIEW", "low", []
        rec["failure_reason"] = reason
    else:
        rec["failure_reason"] = "; ".join(x for x in (rec["failure_reason"], reason) if x)
    rec["reasons"].append(reason)


def cross_checks(secs: list[dict], recs: list[dict]) -> None:
    """Проверки между участками: последовательность цепочки и двойной учёт одной и той же дороги."""
    by_from = defaultdict(list)
    for i, s in enumerate(secs):
        by_from[(s["road"], rs.norm(s["from"]))].append(i)
    for i, s in enumerate(secs):
        for j in by_from.get((s["road"], rs.norm(s["to"])), ()):
            a, b = recs[i]["end"], recs[j]["start"]
            if i == j or not a or not b:
                continue
            d = rs.dist_m((a["lat"], a["lon"]), (b["lat"], b["lon"]))
            for k in (i, j):
                if recs[k]["checks"]["sequence"] is not False:
                    recs[k]["checks"]["sequence"] = d <= SEQ_GAP_M
            if d > SEQ_GAP_M:
                for k, other in ((i, j), (j, i)):
                    demote(recs[k], f"стык с участком {secs[other]['section_id']} расходится на {round(d)} м")

    # рёбра геометрии без учёта направления
    edges = []
    owners = defaultdict(set)
    for i, r in enumerate(recs):
        es = {}
        for d in (r["geometry"] or {}).get("directions", ()):
            c = d["coordinates"]
            for p, q in zip(c, c[1:]):
                key = tuple(sorted((tuple(p), tuple(q))))
                es[key] = rs.dist_m(p, q)
        edges.append(es)
        for k in es:
            owners[k].add(i)
    shared: dict[tuple[int, int], float] = defaultdict(float)
    for k, who in owners.items():
        if len(who) > 1:
            who = sorted(who)
            for x in range(len(who)):
                for y in range(x + 1, len(who)):
                    shared[(who[x], who[y])] += edges[who[x]][k]
    for i, r in enumerate(recs):
        if r["geometry"]:
            r["checks"]["no_overlap"] = True
    for (i, j), ln in sorted(shared.items()):
        share = ln / max(1.0, min(sum(edges[i].values()), sum(edges[j].values())))
        if share > OVERLAP_SHARE:
            for k, other in ((i, j), (j, i)):
                recs[k]["checks"]["no_overlap"] = False
                demote(recs[k], f"{round(100 * share)}% геометрии общее с участком {secs[other]['section_id']} (двойной учёт?)")


def free_gaps(secs: list[dict], recs: list[dict], ends: list, osm: dict, cache: dict) -> None:
    """Бесплатный промежуток между соседними по списку участками одной дороги (их названия концов не стыкуются):
    из достоверных значений берётся минимальное. Только для пар, где оба участка MATCHED. Официальные данные не меняет."""
    for i in range(len(secs) - 1):
        a, b = secs[i], secs[i + 1]
        if a["road"] != b["road"] or rs.norm(a["to"]) == rs.norm(b["from"]) or not (ends[i] and ends[i + 1]) \
                or recs[i]["status"] != "MATCHED" or recs[i + 1]["status"] != "MATCHED":
            continue
        tok = rs.road_token(a["road"])[0]
        g = dg.graph_for(tok, osm, cache)
        values = []
        for u, v in ((ends[i][1], ends[i + 1][0]), (ends[i + 1][0], ends[i][1])):
            if u == v:
                values.append(0)
                continue
            found = route(g, u, v, limit=GAP_LIMIT_M)
            if found and all(tok in osm["all"][w]["own_toks"] for w in found[2]):
                values.append(round(found[0]))
        if values:
            recs[i]["free_gap_after"] = {"to_section": recs[i + 1]["section_id"], "length_m": min(values),
                                         "candidates_m": values, "rule": "минимум из достоверных"}


def write_reports(out: dict, secs: list[dict], outdir: str) -> None:
    rep = os.path.join(outdir, "reports")
    os.makedirs(rep, exist_ok=True)
    recs = out["matches"]
    cnt, km = Counter(), Counter()
    by_road: dict = defaultdict(Counter)
    by_cat: dict = defaultdict(Counter)
    for s, r in zip(secs, recs):
        cnt[r["status"]] += 1
        km[r["status"]] += s["m"]
        by_road[s["road"]][r["status"]] += 1
        by_cat[s["cat"]][r["status"]] += 1
    e = out["osm_extract"]
    total = sum(s["m"] for s in secs)
    L = ["# Статистика сопоставления с OSM", "",
         f"Выгрузка: {e['file']}, SHA-256 `{e['sha256']}`, дата данных {e['data_timestamp'] or 'не указана'}, файл получен {e['file_obtained']}.",
         f"Участков: {len(recs)}, официальная длина {total / 1000:.3f} км.", "",
         "| Статус | Участков | Официальные км | Доля км |", "|---|---|---|---|"]
    L += [f"| {k} | {cnt[k]} | {km[k] / 1000:.1f} | {100 * km[k] / total:.1f}% |" for k in STATUSES]
    for title, table in (("По категориям", by_cat), ("По дорогам", by_road)):
        L += ["", f"## {title}", "", "| | " + " | ".join(STATUSES) + " |", "|---|" + "---|" * len(STATUSES)]
        L += [f"| {k} | " + " | ".join(str(v[s]) for s in STATUSES) + " |" for k, v in sorted(table.items())]
    with open(os.path.join(rep, "statistics.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(L) + "\n")
    head = ["section_id", "status", "road", "official_m", "found_m", "start_point", "end_point", "reason"]
    for name, keep in (("problem_sections.csv", lambda r: r["status"] != "MATCHED"),
                       ("no_geometry.csv", lambda r: r["geometry"] is None)):
        with open(os.path.join(rep, name), "w", encoding="utf-8-sig", newline="") as f:
            w = csv.writer(f, delimiter=";")
            w.writerow(head)
            for s, r in zip(secs, recs):
                if keep(r):
                    w.writerow([r["section_id"], r["status"], s["road"], s["m"],
                                r["geometry"]["found_length_m"] if r["geometry"] else "", s["from"], s["to"],
                                r["failure_reason"] or ""])


def load_official(path: str = OFFICIAL) -> tuple[dict, list[dict]]:
    with open(path, encoding="utf-8") as f:
        ed = json.load(f)["editions"][0]
    secs = [{"section_id": s["section_id"], "road": s["road_number"], "cat": s["road_category"], "from": s["start_point"],
             "to": s["end_point"], "m": s["length_m"]} for s in ed["sections"]]
    return ed, secs


def run(pbf: str, outdir: str = HERE, official: str = OFFICIAL) -> dict:
    ed, secs = load_official(official)
    wanted, cross = set(), set()
    for s in secs:
        wanted.add(rs.road_token(s["road"])[0])
        for key in ("from", "to"):
            cross.update(val for kind, val in rs.parse_anchor(s[key]) if kind == "cross")
    print("Считаю хэш выгрузки и читаю карту...", flush=True)
    info = extract_info(pbf)
    osm = dg.read_all(pbf, wanted, cross)
    idx = dg.build_index(osm)
    cross_nodes: dict = defaultdict(set)
    for w in osm["ways"].values():
        for t in w["toks"]:
            if t in cross:
                cross_nodes[t].update(n for n, _, _ in w["nodes"])
    any_g = dg.Graph(list(osm["mt"].values()))
    cache: dict = {}
    ctx = dg.build_context(secs, osm, idx, cache, cross_nodes)
    today = date.today().isoformat()
    recs, ends = [], []
    for i, s in enumerate(secs):
        row = dg.analyse(s, osm, idx, cache, cross_nodes, any_g, ctx, i)
        rec = {"section_id": s["section_id"], "edition_id": ed["edition_id"]}
        rec.update(match_one(s, row, osm, cache))
        rec["source"] = {"file": info["file"], "sha256": info["sha256"], "obtained": info["file_obtained"]}
        rec["last_checked"] = today
        recs.append(rec)
        ea, eb = chosen_entry(row, "A"), chosen_entry(row, "B")
        ends.append((ea["node"], eb["node"]) if ea and eb else None)
        if (i + 1) % 100 == 0:
            print(f"  разобрано {i + 1} из {len(secs)}", flush=True)
    cross_checks(secs, recs)
    free_gaps(secs, recs, ends, osm, cache)
    out = {"schema_version": 1, "official_source": "official/itd/official_toll_sections.json",
           "official_edition_id": ed["edition_id"], "official_content_sha256": ed["verification"]["content_sha256"],
           "osm_extract": info, "note": "Результаты сопоставления. Официальные данные здесь НЕ хранятся и не изменяются.",
           "matches": recs}
    os.makedirs(outdir, exist_ok=True)
    with open(os.path.join(outdir, "osm_matching.json"), "w", encoding="utf-8") as f:
        f.write('{\n' + ",\n".join(f'"{k}": ' + json.dumps(v, ensure_ascii=False) for k, v in out.items() if k != "matches")
                + ',\n"matches": [\n' + ",\n".join(json.dumps(r, ensure_ascii=False, separators=(",", ":")) for r in recs) + "\n]\n}\n")
    write_reports(out, secs, outdir)
    print("Итог: " + ", ".join(f"{k} {sum(r['status'] == k for r in recs)}" for k in STATUSES))
    return out


def main(argv=None) -> int:
    a = argv if argv is not None else sys.argv[1:]
    if not a:
        print(__doc__)
        return 2
    run(a[0], *a[1:3])
    return 0


if __name__ == "__main__":
    sys.exit(main())
