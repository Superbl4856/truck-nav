import xml.etree.ElementTree as ET

from app.gpx import NS, build_gpx, decode_polyline6
from test_api import BODY, FakeValhalla, make_client


def encode6(points):
    out, plat, plon = [], 0, 0
    for lat, lon in points:
        for cur, prev in ((round(lat * 1e6), plat), (round(lon * 1e6), plon)):
            d = cur - prev
            v = ~(d << 1) if d < 0 else d << 1
            while v >= 0x20:
                out.append(chr((0x20 | (v & 0x1F)) + 63))
                v >>= 5
            out.append(chr(v + 63))
        plat, plon = round(lat * 1e6), round(lon * 1e6)
    return "".join(out)


PTS = [(52.4064, 16.9252), (51.1, 17.03), (50.0647, 19.945)]


def test_decode_roundtrip():
    got = decode_polyline6(encode6(PTS))
    assert len(got) == 3
    for (a, b), (c, d) in zip(PTS, got):
        assert abs(a - c) < 1e-6 and abs(b - d) < 1e-6


def sample_route():
    return {"distance_km": 120.5, "duration_min": 90.0,
            "toll": {"total": 58.0},
            "legs": [{"shape": encode6(PTS),
                      "maneuvers": [{"instruction": "Поверните направо", "begin_shape_index": 1}]}]}


def test_build_gpx():
    root = ET.fromstring(build_gpx(sample_route(), "Тест"))
    ns = {"g": NS}
    assert len(root.findall(".//g:trkpt", ns)) == 3
    names = [w.find("g:name", ns).text for w in root.findall("g:wpt", ns)]
    assert names == ["Старт", "Финиш"]
    assert "58.0 zł" in root.find("g:metadata/g:desc", ns).text


def test_build_gpx_with_maneuvers():
    root = ET.fromstring(build_gpx(sample_route(), "Тест", with_maneuvers=True))
    assert len(root.findall("g:wpt", {"g": NS})) == 3


def test_gpx_endpoint(monkeypatch, tmp_path):
    class V(FakeValhalla):
        async def route(self, points, truck_options, language):
            r = await super().route(points, truck_options, language)
            r["legs"][0]["shape"] = encode6(PTS)
            return r

    with make_client(monkeypatch, tmp_path) as c:
        c.app.state.valhalla = V()
        r = c.post("/route/gpx?maneuvers=true", json=BODY)
        assert r.status_code == 200
        assert r.headers["content-type"].startswith("application/gpx+xml")
        assert "attachment" in r.headers["content-disposition"]
        assert b"<trkpt" in r.content and b"58.0" in r.content


def test_saved_route_gpx(monkeypatch, tmp_path):
    monkeypatch.setenv("SAVED_ROUTES_PATH", str(tmp_path / "routes.json"))

    class V(FakeValhalla):
        async def route(self, points, truck_options, language):
            r = await super().route(points, truck_options, language)
            r["legs"][0]["shape"] = encode6(PTS)
            return r

    with make_client(monkeypatch, tmp_path) as c:
        c.app.state.valhalla = V()
        rid = c.post("/routes", json={"name": "Тест маршрут", "request": BODY}).json()["id"]
        r = c.get(f"/routes/{rid}/gpx")
        assert r.status_code == 200 and b"<trkpt" in r.content
        assert "filename=" in r.headers["content-disposition"]
        assert c.get("/routes/nope/gpx").status_code == 404


def test_gpx_has_toll_start_end_waypoints():
    route = sample_route()
    route["toll"] = {"total": 58.0, "sections": [
        {"roads": ["A2"], "km": 12.3, "cost": 7.1, "verified": True, "category_label": "x",
         "shape": encode6(PTS[:2])}]}
    root = ET.fromstring(build_gpx(route, "Тест"))
    names = [w.find("g:name", {"g": NS}).text for w in root.findall("g:wpt", {"g": NS})]
    assert "e-TOLL начало: A2" in names and "e-TOLL конец: A2" in names
