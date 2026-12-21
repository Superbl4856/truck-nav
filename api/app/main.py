"""API: маршрут для грузовика с учётом веса/высоты/ширины + стоимость e-TOLL."""
from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import date

import httpx
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse

from .config import get_settings
from .gpx import build_gpx
from .models import RouteRequest, Vehicle
from .toll import compute_toll, load_toll_ways, load_tariffs
from .valhalla import ValhallaClient, ValhallaError


@asynccontextmanager
async def lifespan(app: FastAPI):
    s = get_settings()
    http = httpx.AsyncClient(timeout=s["timeout"])
    app.state.http = http
    app.state.valhalla = ValhallaClient(s["valhalla_url"], http)
    app.state.tariffs = load_tariffs(s["tariffs_path"])
    app.state.toll_ways, app.state.startup_warnings = load_toll_ways(
        s["toll_ways_path"], s["toll_overrides_path"])
    yield
    await http.aclose()


app = FastAPI(title="Truck Nav API", version="0.1.0", lifespan=lifespan)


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
                "toll_ways_loaded": len(request.app.state.toll_ways)}
    except Exception as e:  # noqa: BLE001
        raise HTTPException(503, f"Valhalla недоступна: {e}")


@app.get("/tariffs")
async def tariffs(request: Request):
    return request.app.state.tariffs


async def build_route(req: RouteRequest, st) -> dict:
    opts = truck_options(req.vehicle)
    points = [req.origin.model_dump(), *[p.model_dump() for p in req.via],
              req.destination.model_dump()]

    try:
        trip = await st.valhalla.route(points, opts, req.language)
    except ValhallaError as e:
        raise http_error(e)

    legs, edges, warnings = [], [], list(st.startup_warnings)
    toll, toll_ok = None, True
    for leg in trip["legs"]:
        legs.append({
            "shape": leg["shape"],  # polyline, точность 6 знаков
            "distance_km": round(leg["summary"]["length"], 2),
            "duration_min": round(leg["summary"]["time"] / 60, 1),
            "maneuvers": [{
                "instruction": m.get("instruction"),
                "type": m.get("type"),
                "length_km": m.get("length"),
                "time_s": m.get("time"),
                "street_names": m.get("street_names", []),
                "begin_shape_index": m.get("begin_shape_index"),
            } for m in leg.get("maneuvers", [])],
        })
        if toll_ok:
            try:
                edges += await st.valhalla.trace_edges(leg["shape"], opts)
            except ValhallaError:
                toll_ok = False
                warnings.append("Не удалось определить платные участки — "
                                "стоимость проезда не рассчитана.")

    if toll_ok:
        toll = compute_toll(edges, st.toll_ways, st.tariffs,
                            req.toll.gvw_permitted_t, req.toll.euro_class,
                            req.toll.zero_emission, req.date or date.today())
        warnings = warnings + toll["warnings"]

    return {
        "distance_km": round(trip["summary"]["length"], 2),
        "duration_min": round(trip["summary"]["time"] / 60, 1),
        "legs": legs,
        "toll": toll,
        "warnings": warnings,
    }


@app.post("/route")
async def route(req: RouteRequest, request: Request):
    return await build_route(req, request.app.state)


@app.post("/route/gpx")
async def route_gpx(req: RouteRequest, request: Request, maneuvers: bool = False):
    """Тот же маршрут в виде GPX-файла: линия + старт/финиш (+ повороты при maneuvers=true)."""
    data = await build_route(req, request.app.state)
    name = (f"Truck Nav {req.origin.lat:.3f},{req.origin.lon:.3f} - "
            f"{req.destination.lat:.3f},{req.destination.lon:.3f}")
    gpx = build_gpx(data, name, with_maneuvers=maneuvers)
    return Response(gpx, media_type="application/gpx+xml",
                    headers={"Content-Disposition": 'attachment; filename="route.gpx"'})


@app.get("/", include_in_schema=False)
async def index():
    return FileResponse(Path(__file__).parent / "static" / "index.html")
