"""Чтение файла с точками: JSON, CSV, GPX, KML или ZIP/KMZ с ними внутри."""
from __future__ import annotations
import csv, io, json, zipfile
from xml.etree import ElementTree as ET

MAX_BYTES = 10 * 1024 * 1024

def _tag(el) -> str:
    return el.tag.rsplit("}", 1)[-1]

def _child(el, name: str) -> str:
    return next(((c.text or "").strip() for c in el if _tag(c) == name), "")

def _json(text: str) -> list[dict]:
    data = json.loads(text)
    if isinstance(data, dict):
        data = data.get("items")
    if not isinstance(data, list):
        return []
    return [x for x in data if isinstance(x, dict) and "lat" in x and "lon" in x]

def _csv(text: str) -> list[dict]:
    head = text.split("\n", 1)[0]
    reader = csv.DictReader(io.StringIO(text), delimiter=";" if head.count(";") > head.count(",") else ",")
    rows = [{str(k).strip().lower(): v for k, v in row.items() if k} for row in reader]
    return [r for r in rows if r.get("lat") and r.get("lon")]

def _xml(data: bytes) -> list[dict]:
    root = ET.fromstring(data)
    rows: list[dict] = []
    if _tag(root) == "gpx":
        title = next((_child(e, "name") for e in root if _tag(e) == "metadata"), "")
        for w in root:
            if _tag(w) == "wpt":
                rows.append({"layer": _child(w, "type") or title, "name": _child(w, "name"),
                             "description": _child(w, "desc"), "lat": w.get("lat"), "lon": w.get("lon")})
        return rows

    def walk(el, layer):
        if _tag(el) == "Folder":
            layer = _child(el, "name") or layer
        if _tag(el) == "Placemark":
            point = next((e for e in el.iter() if _tag(e) == "coordinates"), None)
            is_point = any(_tag(e) == "Point" for e in el.iter())
            if is_point and point is not None:
                xy = (point.text or "").strip().split(",")
                if len(xy) >= 2:
                    rows.append({"layer": layer, "name": _child(el, "name"),
                                 "description": _child(el, "description"), "lat": xy[1], "lon": xy[0]})
            return
        for c in el:
            walk(c, layer)

    walk(root, "")
    return rows

def _one(data: bytes) -> list[dict]:
    start = data[:200].lstrip(b"\xef\xbb\xbf \t\r\n")
    if start.startswith(b"<"):
        return _xml(data)
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("cp1251")
    if start.startswith((b"[", b"{")):
        return _json(text)
    return _csv(text)

def read_points(data: bytes) -> list[dict]:
    """Список точек {layer,name,description,lat,lon}; ValueError, если точек нет."""
    if len(data) > MAX_BYTES:
        raise ValueError("Файл слишком большой.")
    rows: list[dict] = []
    try:
        if data.startswith(b"PK"):
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                files = [i for i in z.infolist() if i.file_size <= MAX_BYTES]
                # в архиве одни и те же точки в разных форматах: берём один, самый полный
                for ext in (".json", ".csv", ".kml", ".gpx"):
                    found = [_one(z.read(i)) for i in files if i.filename.lower().endswith(ext)]
                    rows = max(found, key=len, default=[])
                    if rows:
                        break
        else:
            rows = _one(data)
    except (ValueError, KeyError, csv.Error, ET.ParseError, zipfile.BadZipFile, RuntimeError):
        rows = []
    if not rows:
        raise ValueError("В этом файле не нашлось точек. Подходят .zip, .json, .csv, .gpx, .kml.")
    return rows[:5000]
