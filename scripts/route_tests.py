"""Шесть контрольных маршрутов (три пары точек в обе стороны) на Valhalla и через API Truck Nav.

Координаты заданы заданием и не меняются. Радиус привязки 20 м применяется только здесь и никуда не сохраняется.
Запуск: python scripts/route_tests.py http://localhost:8002 http://localhost:8080 папка_отчёта
"""
import json
import math
import sys
import time
from collections import defaultdict
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "api"))
from app.gpx import decode_polyline6  # noqa: E402

CASES = [("S7", (54.289927, 18.595533), (54.164282, 19.337260)),
         ("S5", (53.096879, 17.904990), (53.069230, 17.818813)),
         ("A2", (51.891732, 19.635290), (51.994181, 19.913413))]
RADIUS = 20
MIN_ROAD_SHARE = 0.6   # меньшая доля пути по ожидаемой дороге: маршрут проверить
MAX_DETOUR = 1.4       # длиннее прямой во столько раз: маршрут проверить
TRUCK = {"weight": 40, "height": 4.0, "width": 2.55, "length": 16.5, "axle_load": 11.5, "axle_count": 5, "hazmat": False}


def post(url, body):
    r = httpx.post(url, json=body, timeout=120)
    return r.status_code, r.json()


def wait(url, minutes=20):
    for _ in range(minutes * 12):
        try:
            if httpx.get(url, timeout=10).status_code == 200:
                return
        except httpx.HTTPError:
            pass
        time.sleep(5)
    raise SystemExit(f"Нет ответа от {url}")


def straight_km(a, b):
    k = math.cos(math.radians((a[0] + b[0]) / 2))
    return math.hypot(a[0] - b[0], (a[1] - b[1]) * k) * 111.32


def locate(v, p):
    code, data = post(v + "/locate", {"locations": [{"lat": p[0], "lon": p[1], "radius": RADIUS, "search_cutoff": RADIUS}],
                                      "costing": "truck", "costing_options": {"truck": TRUCK}, "verbose": True})
    out = []
    if code == 200:
        for e in data[0].get("edges") or []:
            info = e.get("edge_info") or {}
            at = (e.get("correlated_lat"), e.get("correlated_lon"))
            out.append({"way_id": e.get("way_id") or info.get("way_id"), "names": info.get("names"), "lat": at[0], "lon": at[1],
                        "distance_m": round(straight_km(p, at) * 1000, 1) if at[0] is not None else None})
    return out


def route(v, a, b, exact):
    loc = [{"lat": p[0], "lon": p[1], "type": "break", **({"radius": RADIUS, "search_cutoff": RADIUS} if exact else {})}
           for p in (a, b)]
    code, data = post(v + "/route", {"locations": loc, "costing": "truck", "costing_options": {"truck": TRUCK},
                                     "directions_options": {"units": "kilometers", "language": "ru-RU"}})
    if code != 200:
        return {"error": data.get("error", str(data))}
    leg = data["trip"]["legs"][0]
    code, tr = post(v + "/trace_attributes", {"encoded_polyline": leg["shape"], "shape_match": "edge_walk", "costing": "truck",
                                              "costing_options": {"truck": TRUCK}, "units": "kilometers"})
    names = defaultdict(float)
    ways = []
    for e in tr.get("edges", []) if code == 200 else []:
        for n in e.get("names") or ["без номера"]:
            names[n] += e.get("length", 0)
        ways.append(e.get("way_id"))
    return {"distance_km": round(data["trip"]["summary"]["length"], 3),
            "km_by_name": {k: round(x, 2) for k, x in sorted(names.items(), key=lambda x: -x[1])},
            "maneuvers": [m.get("instruction") for m in leg.get("maneuvers", [])], "way_ids": ways,
            "shape": decode_polyline6(leg["shape"])}


def judge(rec):
    """Список замечаний. Пустой список: по этим проверкам замечаний нет."""
    notes = []
    for side, key in (("начальной", "locate_from"), ("конечной", "locate_to")):
        if not rec[key]:
            notes.append(f"у {side} точки нет дороги в радиусе {RADIUS} м")
    r = rec["radius20"]
    if "error" in r:
        return notes + [f"маршрут не построен: {r['error']}"]
    share = r["km_by_name"].get(rec["name"], 0) / max(r["distance_km"], 0.001)
    detour = r["distance_km"] / max(straight_km(rec["from"], rec["to"]), 0.001)
    rec["road_share"], rec["detour_ratio"] = round(share, 2), round(detour, 2)
    if share < MIN_ROAD_SHARE:
        notes.append(f"по дороге {rec['name']} только {round(share * 100)}% пути")
    if detour > MAX_DETOUR:
        notes.append(f"маршрут длиннее прямой в {detour:.1f} раза: возможен объезд")
    app = rec["app"]
    if app["status"] != 200:
        notes.append(f"приложение не построило маршрут: {app.get('detail')}")
    elif abs(app["distance_km"] - r["distance_km"]) > max(0.3, 0.05 * r["distance_km"]):
        notes.append(f"приложение (без радиуса 20 м) строит другой путь: {app['distance_km']} км против {r['distance_km']} км")
    return notes


def report(results):
    L = ["# Шесть контрольных маршрутов", "",
         "| Маршрут | Км | Доля по дороге | К прямой | В приложении, км | Замечания |", "|---|---|---|---|---|---|"]
    for x in results:
        L.append(f"| {x['name']} {x['direction']} | {x['radius20'].get('distance_km', '—')} | {x.get('road_share', '—')} "
                 f"| {x.get('detour_ratio', '—')} | {x['app'].get('distance_km') or '—'} | {'; '.join(x['notes']) or 'нет'} |")
    L += ["", "Автоматические проверки не заменяют просмотр линии на карте."]
    return "\n".join(L) + "\n"


def run(v, api, out):
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    res = []
    for name, p, q in CASES:
        for label, a, b in (("туда", p, q), ("обратно", q, p)):
            rec = {"name": name, "direction": label, "from": a, "to": b, "locate_from": locate(v, a),
                   "locate_to": locate(v, b), "radius20": route(v, a, b, True)}
            code, d = post(api + "/route", {"origin": {"lat": a[0], "lon": a[1]}, "destination": {"lat": b[0], "lon": b[1]}})
            rec["app"] = {"status": code, "distance_km": d.get("distance_km"), "toll": d.get("toll"),
                          "warnings": d.get("warnings"), "detail": d.get("detail")}
            rec["notes"] = judge(rec)
            res.append(rec)
            print(f"{name} {label}: {rec['radius20'].get('distance_km', '—')} км; замечания: {'; '.join(rec['notes']) or 'нет'}")
    (out / "route_tests.json").write_text(json.dumps(res, ensure_ascii=False), "utf-8")
    (out / "route_report.md").write_text(report(res), "utf-8")
    return res


if __name__ == "__main__":
    wait(sys.argv[1] + "/status")
    wait(sys.argv[2] + "/health")
    run(*sys.argv[1:4])
