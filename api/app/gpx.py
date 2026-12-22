"""Экспорт построенного маршрута в GPX (для OsmAnd и других офлайн-приложений)."""
from __future__ import annotations

import xml.etree.ElementTree as ET

NS = "http://www.topografix.com/GPX/1/1"


def decode_polyline6(s: str) -> list[tuple[float, float]]:
    """Polyline Valhalla (точность 6 знаков) -> [(lat, lon), ...]."""
    coords, i, lat, lon = [], 0, 0, 0
    while i < len(s):
        for axis in (0, 1):
            shift = result = 0
            while True:
                b = ord(s[i]) - 63
                i += 1
                result |= (b & 0x1F) << shift
                shift += 5
                if b < 0x20:
                    break
            delta = ~(result >> 1) if result & 1 else result >> 1
            if axis == 0:
                lat += delta
            else:
                lon += delta
        coords.append((lat / 1e6, lon / 1e6))
    return coords


def encode_polyline6(points) -> str:
    """[(lat, lon), ...] -> polyline (точность 6 знаков)."""
    out, plat, plon = [], 0, 0
    for lat, lon in points:
        cur_lat, cur_lon = round(lat * 1e6), round(lon * 1e6)
        for cur, prev in ((cur_lat, plat), (cur_lon, plon)):
            d = cur - prev
            v = ~(d << 1) if d < 0 else d << 1
            while v >= 0x20:
                out.append(chr((0x20 | (v & 0x1F)) + 63))
                v >>= 5
            out.append(chr(v + 63))
        plat, plon = cur_lat, cur_lon
    return "".join(out)


def _wpt(root: ET.Element, lat: float, lon: float, name: str, desc: str = "") -> None:
    w = ET.SubElement(root, "wpt", lat=f"{lat:.6f}", lon=f"{lon:.6f}")
    ET.SubElement(w, "name").text = name
    if desc:
        ET.SubElement(w, "desc").text = desc


def build_gpx(route: dict, name: str, with_maneuvers: bool = False) -> bytes:
    """route — ответ /route. Возвращает GPX 1.1 (UTF-8)."""
    ET.register_namespace("", NS)
    root = ET.Element(f"{{{NS}}}gpx", version="1.1", creator="Truck Nav")
    toll = route.get("toll")
    desc = f"{route['distance_km']} км, {route['duration_min']} мин"
    if toll:
        desc += f", e-TOLL {toll['total']} zł"
    else:
        desc += ", e-TOLL не рассчитан"
    meta = ET.SubElement(root, "metadata")
    ET.SubElement(meta, "name").text = name
    ET.SubElement(meta, "desc").text = desc

    legs = [decode_polyline6(l["shape"]) for l in route["legs"]]
    if not legs or not legs[0]:
        raise ValueError("В маршруте нет геометрии")

    first = legs[0][0]
    last = legs[-1][-1]
    _wpt(root, *first, "Старт")
    for n, leg in enumerate(legs[:-1], 1):
        _wpt(root, *leg[-1], f"Точка {n}")
    _wpt(root, *last, "Финиш", desc)

    if toll:
        for sec in toll.get("sections", []):
            if not sec.get("shape"):
                continue
            pts = decode_polyline6(sec["shape"])
            if not pts:
                continue
            road = ", ".join(sec.get("roads") or []) or sec.get("category_label", "")
            info = f"{road}: {sec['km']} км, {sec['cost']} zł" + ("" if sec.get("verified") else " (оценка)")
            _wpt(root, *pts[0], f"e-TOLL начало: {road}"[:60], info)
            _wpt(root, *pts[-1], f"e-TOLL конец: {road}"[:60], info)

    for sec in route.get("restricted") or []:
        if not sec.get("shape") or sec.get("kind") != "forbidden":
            continue
        pts = decode_polyline6(sec["shape"])
        if pts:
            road = ", ".join(sec.get("roads") or []) or "участок"
            why = "; ".join(sec.get("reasons") or [])
            _wpt(root, *pts[0], f"ЗАПРЕТ начало: {road}"[:60], f"{road}: {why}")
            _wpt(root, *pts[-1], f"ЗАПРЕТ конец: {road}"[:60], f"{road}: {why}")

    if with_maneuvers:
        for leg, pts in zip(route["legs"], legs):
            for m in leg["maneuvers"]:
                idx = m.get("begin_shape_index")
                if m.get("instruction") and idx is not None and idx < len(pts):
                    _wpt(root, *pts[idx], m["instruction"][:60], m["instruction"])

    trk = ET.SubElement(root, "trk")
    ET.SubElement(trk, "name").text = name
    ET.SubElement(trk, "desc").text = desc
    for pts in legs:
        seg = ET.SubElement(trk, "trkseg")
        for lat, lon in pts:
            ET.SubElement(seg, "trkpt", lat=f"{lat:.6f}", lon=f"{lon:.6f}")

    ET.indent(root)
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)
