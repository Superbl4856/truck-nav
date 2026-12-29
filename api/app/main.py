"""API: маршрут для грузовика с учётом веса/высоты/ширины + стоимость e-TOLL."""
from __future__ import annotations

from contextlib import asynccontextmanager
import re
import json
from datetime import date, datetime

from typing import Optional

import httpx
from starlette.middleware.gzip import GZipMiddleware
from pathlib import Path
from urllib.parse import quote

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse

from .config import get_settings
from . import corrections as corr
from .gpx import build_gpx, decode_polyline6, encode_polyline6
from .corrections import near_any
from .restrict import (check_edge, load_geometry, load_restrictions, restricted_sections,
                       restrictions_geojson, load_weigh)
from . import saved, places
from .points_file import read_points
from .models import RouteRequest, SaveRouteRequest, Vehicle
from .etoll_net import TollNet
from .toll import compute_toll, load_private_ways, load_tariffs
from .valhalla import ValhallaClient, ValhallaError


@asynccontextmanager
async def lifespan(app: FastAPI):
    s = get_settings()
    http = httpx.AsyncClient(timeout=s["timeout"])
    app.state.http = http
    app.state.valhalla = ValhallaClient(s["valhalla_url"], http)
    app.state.tariffs = load_tariffs(s["tariffs_path"])
    app.state.toll_ways, app.state.startup_warnings = load_private_ways(s["toll_extra_path"])
    app.state.etoll_net = TollNet.load(s["etoll_net_path"])
    app.state.restrictions, r_warn = load_restrictions(s["restricted_ways_path"])
    app.state.restricted_geo = load_geometry(s["restricted_geo_path"])
    app.state.weigh = load_weigh(s["weigh_path"])
    app.state.startup_warnings += r_warn
    app.state.corrections_path = s["corrections_path"]
    app.state.places_path = str(Path(s["corrections_path"]).parent / "places.json")
    yield
    await http.aclose()


app = FastAPI(title="Truck Nav API", version="0.1.0", lifespan=lifespan)
app.add_middleware(GZipMiddleware, minimum_size=2000)


def truck_options(v: Vehicle) -> dict:
    return {"weight": v.weight_t, "height": v.height_m, "width": v.width_m,
            "length": v.length_m, "axle_load": v.axle_load_t,
            "axle_count": v.axle_count, "hazmat": v.hazmat}


def http_error(e: ValhallaError) -> HTTPException:
    if e.code == 442:
        return HTTPException(404, "Маршрут не найден для таких параметров "
                                  "(возможно, вес/высота/ширина не проходят ни по одной дороге).")
    if e.code in (171, 170):
        return HTTPException(422, "Рядом с одной из точек нет дороги, доступной для грузовика.")
    if e.status == 503:
        return HTTPException(503, e.message)
    return HTTPException(400, f"Ошибка сервера маршрутов: {e.message}")


@app.get("/health")
async def health(request: Request):
    try:
        await request.app.state.valhalla.status()
        return {"api": "ok", "valhalla": "ok",
                "toll_ways_loaded": len(request.app.state.toll_ways),
                "restricted_ways_loaded": len(request.app.state.restrictions)}
    except Exception as e:  # noqa: BLE001
        raise HTTPException(503, f"Valhalla недоступна: {e}")


@app.get("/tariffs")
async def tariffs(request: Request):
    return request.app.state.tariffs


RELAX_CODES = (442, 171, 170)  # Valhalla: маршрута для такого грузовика нет / нет подходящей дороги


def fmt_maneuver(m: dict) -> dict:
    return {"instruction": m.get("instruction"), "type": m.get("type"),
            "length_km": m.get("length"), "time_s": m.get("time"),
            "street_names": m.get("street_names", []),
            "roundabout_exit_count": m.get("roundabout_exit_count"),
            "begin_shape_index": m.get("begin_shape_index"),
            "verbal_alert": m.get("verbal_transition_alert_instruction"),
            "verbal_pre": m.get("verbal_pre_transition_instruction"),
            "verbal_post": m.get("verbal_post_transition_instruction")}


def _join(parts: list[list]) -> tuple[list, list[int]]:
    """Склейка списков точек без дублей на стыках; возвращает (точки, индекс начала каждой части)."""
    out: list = []
    starts: list[int] = []
    for part in parts:
        part = [tuple(p) for p in part]
        if out and part and abs(out[-1][0] - part[0][0]) < 5e-6 and abs(out[-1][1] - part[0][1]) < 5e-6:
            part = part[1:]
            starts.append(len(out) - 1)
        else:
            starts.append(len(out))
        out += part
    return out, starts


def _midpoint(coords: list) -> tuple[float, float]:
    """Точка на середине ломаной (для «обойти это ребро»)."""
    seg = [(coords[k], coords[k + 1]) for k in range(len(coords) - 1)]
    if not seg:
        return tuple(coords[0])
    (a, b) = seg[len(seg) // 2]
    return ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)


async def find_mid(a, b, st, opts: dict, language: str, vehicle, deny=(), allow=(), removed=()):
    """Маршрут между двумя разрешёнными точками. Сначала настоящий грузовой (Valhalla);
    если его нет, то обычный, в обход рёбер, где грузовику нельзя по тегам карты."""
    pts = [{"lat": a[0], "lon": a[1]}, {"lat": b[0], "lon": b[1]}]
    try:
        mleg = (await st.valhalla.route(pts, opts, language,
                                            **({"exclude": list(deny)} if deny else {})))["legs"][0]
        return mleg, await st.valhalla.trace_edges(mleg["shape"], opts)
    except ValhallaError:
        pass
    best, excl = None, list(deny)
    for _ in range(4):
        try:
            mleg = (await st.valhalla.route(pts, {}, language, costing="auto",
                                            exclude=excl or None))["legs"][0]
            medges = await st.valhalla.trace_edges(mleg["shape"], {}, costing="auto")
        except ValhallaError:
            break
        best = (mleg, medges)
        bad = [e for e in medges if e.get("coords")
               and check_edge(st.restrictions.get(e.get("way_id")), e["coords"], vehicle, removed)
               and not near_any(e["coords"], allow)]
        if not bad:
            break
        excl = (excl + [_midpoint(e["coords"]) for e in bad])[:50]
    return best


async def stitch_leg(leg: dict, edges: list[dict], st, opts: dict, language: str, vehicle,
                     deny=(), allow=(), removed=()):
    """Обычный (auto) маршрут может начинаться/кончаться в запретной зоне — эти «хвосты»
    остаются как есть (будут красными). Всё между первым и последним разрешённым ребром
    пересчитывается: грузовым маршрутом, а если его нет, то в обход запретных дорог."""
    restr = st.restrictions
    flags = [check_edge(restr.get(e.get("way_id")), e.get("coords"), vehicle, removed) is not None
             and not near_any(e.get("coords"), allow) for e in edges]
    legal = [k for k, f in enumerate(flags) if not f]
    if not legal:
        return None
    i, j = legal[0], legal[-1]
    if i == 0 and j == len(edges) - 1 and not any(flags):
        return None
    a, b = edges[i].get("coords"), edges[j].get("coords")
    if not a or not b:
        return None
    found = await find_mid(a[0], b[-1], st, opts, language, vehicle, deny, allow, removed)
    if not found:
        return None
    mleg, mid_edges = found

    head, _ = _join([e.get("coords", []) for e in edges[:i]])
    tail, _ = _join([e.get("coords", []) for e in edges[j + 1:]])
    coords, starts = _join([head, decode_polyline6(mleg["shape"]), tail])

    kh, kt = edges[i].get("begin_shape_index"), edges[j].get("end_shape_index")
    mans = []
    if i > 0 and kh is not None:
        mans += [m for m in leg["maneuvers"] if (m.get("begin_shape_index") or 0) < kh]
    for m in mleg["maneuvers"]:
        if (i > 0 and m.get("type") in (1, 2, 3)) or (j < len(edges) - 1 and m.get("type") in (4, 5, 6)):
            continue
        mans.append({**m, "begin_shape_index": (m.get("begin_shape_index") or 0) + starts[1]})
    if j < len(edges) - 1 and kt is not None:
        mans += [{**m, "begin_shape_index": starts[2] + (m["begin_shape_index"] - kt)}
                 for m in leg["maneuvers"] if (m.get("begin_shape_index") or 0) > kt]

    side_km = sum(float(e.get("length", 0)) for e in edges[:i] + edges[j + 1:])
    rl = leg["summary"]
    per_km = rl["time"] / rl["length"] if rl["length"] else 0
    km = side_km + mleg["summary"]["length"]
    sec = mleg["summary"]["time"] + per_km * side_km
    new_leg = {"shape": encode_polyline6(coords), "distance_km": round(km, 2),
               "duration_min": round(sec / 60, 1), "maneuvers": [fmt_maneuver(m) for m in mans]}
    return new_leg, edges[:i] + mid_edges + edges[j + 1:]


async def try_allow_route(points, allow, base_trip, st, req, go, removed=()):
    """Водитель отметил «здесь можно проехать» там, где карта запрещает. Пробуем маршрут через
    такую точку (обычные дороги). Берём его, только если он короче и на нём нет других запретов."""
    base_len = float(base_trip["summary"]["length"])
    legs_pts = [decode_polyline6(l["shape"]) for l in base_trip["legs"]]
    cands = []
    through = list(allow) + [tuple(h["path"][len(h["path"]) // 2]) for h in removed]
    for p in through:
        best = min(((corr.nearest_vertex(c, p), k) for k, c in enumerate(legs_pts)), default=None)
        if best and 60 < best[0] <= 3000:  # дальше 3 км не имеет смысла; ближе 60 м — уже едем там
            cands.append((best[0], best[1], p))
    for _, k, p in sorted(cands)[:3]:
        pts = points[:k + 1] + [{"lat": p[0], "lon": p[1]}] + points[k + 1:]
        try:
            trip = await go("auto", {}, pts)
            if float(trip["summary"]["length"]) > base_len * 0.98:
                continue
            edges = []
            for leg in trip["legs"]:
                edges += await st.valhalla.trace_edges(leg["shape"], {}, costing="auto")
        except ValhallaError:
            continue
        if not restricted_sections(edges, st.restrictions, req.vehicle, allow, removed):
            return trip
    return None


async def build_route(req: RouteRequest, st) -> dict:
    opts = truck_options(req.vehicle)
    points = [req.origin.model_dump(), *[p.model_dump() for p in req.via],
              req.destination.model_dump()]

    items = corr.load(getattr(st, "corrections_path", None))
    deny = corr.denies(items, req.vehicle)
    allow = corr.allows(items)
    removed = corr.hides(items)
    notes: list[str] = []

    async def go(costing: str, o: dict, pts: list[dict]):
        """Маршрут с учётом отметок «нельзя»; если с ними маршрута нет, то без них (с предупреждением)."""
        kw = {} if costing == "truck" else {"costing": costing}
        try:
            return await st.valhalla.route(pts, o, req.language, **kw,
                                           **({"exclude": deny} if deny else {}))
        except ValhallaError as e:
            if not deny or e.code not in RELAX_CODES:
                raise
            if not any("не учтены" in n for n in notes):
                notes.append("Ваши отметки «нельзя проехать» не учтены: с ними маршрута нет.")
            return await st.valhalla.route(pts, o, req.language, **kw)

    relaxed = False
    via_allow = False
    try:
        trip = await go("truck", opts, points)
    except ValhallaError as e:
        if e.code not in RELAX_CODES:
            raise http_error(e)
        try:  # маршрут без ограничений грузовика — чтобы показать, где именно нельзя
            trip = await go("auto", {}, points)
        except ValhallaError:
            raise http_error(e)
        relaxed = True
    if not relaxed and (allow or removed) and st.restrictions:
        alt = await try_allow_route(points, allow, trip, st, req, go, removed)
        if alt:
            trip, via_allow = alt, True
    t_costing, t_opts = ("auto", {}) if (relaxed or via_allow) else ("truck", opts)

    legs, edges, warnings = [], [], list(st.startup_warnings)
    toll, trace_ok = None, True
    for leg in trip["legs"]:
        leg_d = {"shape": leg["shape"],  # polyline, точность 6 знаков
                 "distance_km": round(leg["summary"]["length"], 2),
                 "duration_min": round(leg["summary"]["time"] / 60, 1),
                 "maneuvers": [fmt_maneuver(m) for m in leg.get("maneuvers", [])]}
        leg_edges = None
        try:
            leg_edges = await st.valhalla.trace_edges(leg["shape"], t_opts, costing=t_costing)
        except ValhallaError:
            if trace_ok:
                warnings.append("Не удалось определить платные участки — "
                                "стоимость проезда не рассчитана.")
            trace_ok = False
        if relaxed and leg_edges and st.restrictions:
            stitched = await stitch_leg(leg, leg_edges, st, opts, req.language, req.vehicle,
                                        deny, allow, removed)
            if stitched:
                leg_d, leg_edges = stitched
        legs.append(leg_d)
        edges += leg_edges or []

    if trace_ok:
        toll = compute_toll(edges, st.toll_ways, st.tariffs,
                            req.toll.gvw_permitted_t, req.toll.euro_class,
                            req.toll.zero_emission, req.date or date.today(), net=st.etoll_net)
        warnings = warnings + toll["warnings"]

    restricted = (restricted_sections(edges, st.restrictions, req.vehicle, allow, removed)
                  if st.restrictions else [])
    forb = sum(s["km"] for s in restricted if s["kind"] == "forbidden")
    dest = sum(s["km"] for s in restricted if s["kind"] == "destination")
    if relaxed:
        warnings.insert(0, "Полностью разрешённого для вашего грузовика маршрута между этими точками "
                           "нет (старт или финиш в запретной зоне, либо нет объезда). Маршрут "
                           "построен по обычным дорогам, запретные участки отмечены красным.")
    if forb > 0:
        warnings.append(f"Запрещено для вашего грузовика (по данным карты): {forb:.1f} км — "
                        "красные участки. Ориентируйтесь на знаки.")
    if dest > 0:
        warnings.append(f"Только для местной доставки: {dest:.1f} км — оранжевые участки.")
    if relaxed and st.restrictions and forb == 0:
        warnings.append("Карта не показывает, чем именно ограничен проезд: смотрите знаки.")

    if deny:
        warnings.append(f"Учтено ваших отметок «нельзя проехать»: {len(deny)}.")
    if via_allow:
        warnings.append("Маршрут идёт через участок, который вы отметили как проезжий (это ваша "
                        "отметка, карта его запрещает). Ориентируйтесь на знаки.")
    warnings += notes
    use_legs = relaxed or via_allow
    distance = (round(sum(l["distance_km"] for l in legs), 2) if use_legs
                else round(trip["summary"]["length"], 2))
    duration = (round(sum(l["duration_min"] for l in legs), 1) if use_legs
                else round(trip["summary"]["time"] / 60, 1))
    return {
        "distance_km": distance,
        "duration_min": duration,
        "legs": legs,
        "toll": toll,
        "restricted": restricted,
        "relaxed": relaxed,
        "warnings": warnings,
    }


@app.post("/route")
async def route(req: RouteRequest, request: Request):
    return await build_route(req, request.app.state)


@app.post("/route/gpx")
async def route_gpx(req: RouteRequest, request: Request, maneuvers: bool = False):
    """Тот же маршрут в виде GPX-файла: линия + старт/финиш (+ повороты при maneuvers=true)."""
    name = (f"Truck Nav {req.origin.lat:.3f},{req.origin.lon:.3f} - "
            f"{req.destination.lat:.3f},{req.destination.lon:.3f}")
    return await gpx_response(req, request, name, maneuvers)


def attachment(content: bytes | str, media_type: str, filename: str) -> Response:
    ascii_name = "".join(c if c.isascii() and (c.isalnum() or c in "-_.") else "_"
                         for c in filename)
    disposition = (f'attachment; filename="{ascii_name}"; '
                   f"filename*=UTF-8''{quote(filename)}")
    return Response(content, media_type=media_type,
                    headers={"Content-Disposition": disposition})


async def gpx_response(req: RouteRequest, request: Request, name: str, maneuvers: bool,
                       filename: str = "route.gpx") -> Response:
    data = await build_route(req, request.app.state)
    return attachment(build_gpx(data, name, with_maneuvers=maneuvers),
                      "application/gpx+xml", filename)


async def app_response(req: RouteRequest, request: Request, name: str,
                       filename: str = "route.truckroute.json") -> Response:
    """Файл маршрута для приложения на телефоне: линия, повороты с голосовыми фразами,
    платные и запретные участки, параметры машины."""
    data = await build_route(req, request.app.state)
    doc = {"format": "truck-nav-route", "version": 1, "name": name,
           "created": datetime.now().isoformat(timespec="seconds"),
           "vehicle": req.vehicle.model_dump(), **data}
    return attachment(json.dumps(doc, ensure_ascii=False, separators=(",", ":")),
                      "application/json", filename)


@app.post("/route/app")
async def route_app(req: RouteRequest, request: Request, name: str = ""):
    name = name or (f"Маршрут {req.origin.lat:.3f},{req.origin.lon:.3f} → "
                    f"{req.destination.lat:.3f},{req.destination.lon:.3f}")
    return await app_response(req, request, name)


@app.get("/routes")
async def routes_list():
    return saved.list_routes(get_settings()["saved_routes_path"])


@app.post("/routes")
async def routes_save(body: SaveRouteRequest):
    req = body.request.model_dump(mode="json")
    req["date"] = None  # при открытии подставляется дата рейса заново
    return saved.add_route(get_settings()["saved_routes_path"], body.name, req)


@app.delete("/routes/{route_id}")
async def routes_delete(route_id: str):
    if not saved.delete_route(get_settings()["saved_routes_path"], route_id):
        raise HTTPException(404, "Маршрут не найден")
    return {"ok": True}


@app.get("/routes/{route_id}/gpx")
async def routes_gpx(route_id: str, request: Request, maneuvers: bool = False):
    item = saved.get_route(get_settings()["saved_routes_path"], route_id)
    if not item:
        raise HTTPException(404, "Маршрут не найден")
    req = RouteRequest.model_validate(item["request"])
    return await gpx_response(req, request, item["name"], maneuvers, re.sub(r'[\\/:*?"<>|\r\n]+', " ", item["name"]).strip()[:80] + ".gpx")


@app.get("/routes/{route_id}/app")
async def routes_app(route_id: str, request: Request):
    item = saved.get_route(get_settings()["saved_routes_path"], route_id)
    if not item:
        raise HTTPException(404, "Маршрут не найден")
    req = RouteRequest.model_validate(item["request"])
    return await app_response(req, request, item["name"], f"{item['name']}.truckroute.json")


@app.get("/places")
async def places_list(request: Request):
    return places.list_places(request.app.state.places_path)


@app.post("/places")
async def places_save(body: dict, request: Request):
    try:
        return places.upsert(request.app.state.places_path, body)
    except (KeyError, TypeError, ValueError) as e:
        raise HTTPException(400, str(e))


@app.post("/places/import")
async def places_import(request: Request):
    try:
        rows = read_points(await request.body())
    except ValueError as e:
        raise HTTPException(400, str(e))
    return places.import_points(request.app.state.places_path, rows)


@app.post("/places/sync")
async def places_sync(body: dict, request: Request):
    items, folders = body.get("places"), body.get("folders")
    if not isinstance(items, list) or not isinstance(folders, list) or len(items) > 20000 or len(folders) > 500:
        raise HTTPException(400, "Неверный список мест.")
    return places.sync(request.app.state.places_path, items, folders)


@app.get("/folders")
async def folders_list(request: Request):
    return places.list_folders(request.app.state.places_path)


@app.post("/folders")
async def folders_save(body: dict, request: Request):
    try:
        return places.upsert_folder(request.app.state.places_path, body)
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.delete("/folders/{folder_id}")
async def folders_delete(folder_id: str, request: Request):
    if not places.remove_folder(request.app.state.places_path, folder_id):
        raise HTTPException(404, "Папка не найдена")
    return {"ok": True}


@app.delete("/places/{place_id}")
async def places_delete(place_id: str, request: Request):
    if not places.remove(request.app.state.places_path, place_id):
        raise HTTPException(404, "Место не найдено")
    return {"ok": True}


@app.get("/corrections")
async def corrections_list(request: Request):
    return corr.active(corr.load(request.app.state.corrections_path))


@app.post("/corrections/sync")
async def corrections_sync(body: dict, request: Request):
    """Телефон присылает все свои отметки, получает общий список (с метками удаления)."""
    items = body.get("items")
    if not isinstance(items, list) or len(items) > 2000:
        raise HTTPException(400, "Ожидается {\"items\": [...]}")
    clean_items = [c for c in (corr.clean(i) for i in items) if c]
    await corr.fill_paths(clean_items, request.app.state.valhalla)
    return corr.merge(request.app.state.corrections_path, clean_items)


@app.delete("/corrections/{cid}")
async def corrections_delete(cid: str, request: Request):
    if not corr.remove(request.app.state.corrections_path, cid):
        raise HTTPException(404, "Отметка не найдена")
    return {"ok": True}


@app.get("/map/restrictions")
async def map_restrictions(request: Request, weight_t: float = 40, height_m: float = 4.0,
                           width_m: float = 2.55, length_m: float = 16.5, axle_load_t: float = 11.5,
                           bbox: Optional[str] = None):
    """Запретные для этого грузовика дороги в виде GeoJSON (линии + значки в начале и конце)."""
    st = request.app.state
    if not st.restricted_geo:
        raise HTTPException(404, "Геометрия запретных дорог не создана. На ноутбуке выполните: "
                                 "docker compose run --rm extract")
    try:
        v = Vehicle(weight_t=weight_t, height_m=height_m, width_m=width_m, length_m=length_m,
                    axle_load_t=axle_load_t)
        box = tuple(float(x) for x in bbox.split(",")) if bbox else None
        if box is not None and len(box) != 4:
            raise ValueError
    except (ValueError, TypeError):
        raise HTTPException(400, "Неверные параметры")
    return restrictions_geojson(st.restrictions, st.restricted_geo, v, box, st.weigh)


@app.get("/map/info")
async def map_info():
    p = Path(get_settings()["map_path"])
    return {"available": p.is_file(), "size_mb": round(p.stat().st_size / 1e6) if p.is_file() else 0}


@app.get("/map/poland.mbtiles")
async def map_file():
    """Оффлайн-карта для приложения (векторные тайлы), делается командой tiles."""
    p = Path(get_settings()["map_path"])
    if not p.is_file():
        raise HTTPException(404, "Файл карты не создан: docker compose run --rm tiles")
    return FileResponse(p, media_type="application/octet-stream", filename="poland.mbtiles")


@app.get("/", include_in_schema=False)
async def index():
    return FileResponse(Path(__file__).parent / "static" / "index.html")


# ---------------------------------------------------------------- экран участков e-TOLL (та же сеть, что и в расчёте)
_NO_CACHE = {"Cache-Control": "no-cache"}


@app.get("/etoll", include_in_schema=False)
async def etoll_page():
    return FileResponse(Path(__file__).parent / "static" / "etoll.html", headers=_NO_CACHE)


@app.get("/etoll-layer.js", include_in_schema=False)
async def etoll_script():
    return FileResponse(Path(__file__).parent / "static" / "etoll-layer.js", media_type="application/javascript", headers=_NO_CACHE)


@app.get("/etoll/data.json")
async def etoll_data(request: Request):
    return JSONResponse({"sections": request.app.state.etoll_net.map_sections()}, headers=_NO_CACHE)
