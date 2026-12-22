"""Клиент Valhalla: маршрут + список рёбер маршрута (для расчёта платных участков)."""
from __future__ import annotations

import httpx

from .gpx import decode_polyline6

MILE_KM = 1.609344


class ValhallaError(Exception):
    def __init__(self, status: int, code, message: str):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message


class ValhallaClient:
    def __init__(self, base_url: str, http: httpx.AsyncClient):
        self.base_url = base_url
        self.http = http

    async def _post(self, path: str, payload: dict) -> dict:
        try:
            r = await self.http.post(f"{self.base_url}{path}", json=payload)
        except httpx.RequestError as e:
            raise ValhallaError(503, None, f"Сервер маршрутов недоступен: {e}") from e
        if r.status_code != 200:
            try:
                body = r.json()
            except ValueError:
                body = {}
            raise ValhallaError(r.status_code, body.get("error_code"),
                                body.get("error", r.text[:200]))
        return r.json()

    async def status(self) -> dict:
        r = await self.http.get(f"{self.base_url}/status")
        r.raise_for_status()
        return r.json()

    async def route(self, points: list[dict], truck_options: dict, language: str,
                    costing: str = "truck", exclude: list[tuple] | None = None) -> dict:
        payload = {
            "locations": [{"lat": p["lat"], "lon": p["lon"], "type": "break"} for p in points],
            "costing": costing,
            "costing_options": {costing: truck_options},
            "directions_options": {"units": "kilometers", "language": language},
        }
        if exclude:  # обойти рёбра, к которым привязаны эти точки (lat, lon)
            payload["exclude_locations"] = [{"lat": la, "lon": lo} for la, lo in exclude]
        data = await self._post("/route", payload)
        return data["trip"]

    async def trace_edges(self, encoded_polyline: str, truck_options: dict,
                          costing: str = "truck") -> list[dict]:
        """Рёбра дорожного графа вдоль маршрута: way_id, длина (км), класс, имена, toll."""
        base = {
            "encoded_polyline": encoded_polyline,
            "costing": costing,
            "costing_options": {costing: truck_options},
            "units": "kilometers",
            "filters": {
                "attributes": ["edge.way_id", "edge.length", "edge.road_class",
                               "edge.toll", "edge.names", "edge.begin_shape_index",
                               "edge.end_shape_index", "shape"],
                "action": "include",
            },
        }
        last: ValhallaError | None = None
        for mode in ("edge_walk", "map_snap"):
            try:
                data = await self._post("/trace_attributes", {**base, "shape_match": mode})
            except ValhallaError as e:
                last = e
                continue
            factor = MILE_KM if data.get("units") == "miles" else 1.0
            edges = data.get("edges", [])
            coords = decode_polyline6(data["shape"]) if data.get("shape") else []
            for e in edges:
                e["length"] = float(e.get("length", 0)) * factor
                b, f = e.get("begin_shape_index"), e.get("end_shape_index")
                if coords and b is not None and f is not None:
                    e["coords"] = coords[b:f + 1]
            return edges
        assert last is not None
        raise last
