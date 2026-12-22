import json

from fastapi.testclient import TestClient

from app.gpx import decode_polyline6
from app.models import Vehicle
from app.restrict import check_way, restricted_sections
from app.valhalla import ValhallaError
from test_gpx import encode6

import sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "scripts"))
from extract_toll_ways import restriction_of  # noqa: E402

V = Vehicle(weight_t=40, height_m=4.0, width_m=2.55, length_m=16.5, axle_load_t=11.5)


def test_restriction_of_tags():
    assert restriction_of({"highway": "residential", "hgv": "no"}) == {"hgv": "no"}
    assert restriction_of({"highway": "residential", "maxweight": "7.5"}) == {"w": 7.5}
    assert restriction_of({"highway": "residential", "maxweight": "7.5 t", "maxheight": "3,5"}) == {"w": 7.5, "h": 3.5}
    assert restriction_of({"highway": "residential", "maxweight": "7500"}) == {"w": 7.5}
    assert restriction_of({"highway": "residential", "maxheight": "default"}) is None
    assert restriction_of({"highway": "primary", "motor_vehicle": "no", "hgv": "yes"}) is None
    assert restriction_of({"highway": "path", "access": "no"}) == {"acc": "no"}
    assert restriction_of({"highway": "primary"}) is None


def test_check_way():
    assert check_way(None, V) is None
    assert check_way({"hgv": "no"}, V)[0] == "forbidden"
    assert check_way({"w": 7.5}, V)[0] == "forbidden"
    assert check_way({"w": 44}, V) is None
    assert check_way({"h": 3.5}, V)[0] == "forbidden"
    assert check_way({"h": 4.2}, V) is None
    assert check_way({"wd": 2.5}, V)[0] == "forbidden"
    assert check_way({"ax": 8}, V)[0] == "forbidden"
    assert check_way({"hgv": "destination"}, V)[0] == "destination"


def test_restricted_sections_merge():
    edges = [{"way_id": 1, "length": 1.0, "names": ["A"], "coords": [(52.0, 17.0), (52.1, 17.1)]},
             {"way_id": 1, "length": 1.0, "names": ["A"], "coords": [(52.1, 17.1), (52.2, 17.2)]},
             {"way_id": 9, "length": 3.0, "coords": [(52.2, 17.2), (52.3, 17.3)]},
             {"way_id": 1, "length": 2.0, "names": ["B"], "coords": [(52.3, 17.3), (52.4, 17.4)]}]
    secs = restricted_sections(edges, {1: {"hgv": "no"}}, V)
    assert len(secs) == 2 and secs[0]["km"] == 2.0 and secs[1]["roads"] == ["B"]
    assert len(decode_polyline6(secs[0]["shape"])) == 3


P = [(52.0, 17.0), (52.1, 17.1), (52.2, 17.2), (52.3, 17.3)]


class FakeRelaxed:
    """Грузовой маршрут не найден; обычный есть, но его первое ребро запрещено."""
    def __init__(self):
        self.calls = []

    async def status(self):
        return {}

    async def route(self, points, opts, language, costing="truck", exclude=None):
        self.calls.append((costing, len(points)))
        if costing == "truck" and len(points) == 2 and points[0]["lat"] == 52.0:
            raise ValhallaError(400, 442, "No path")
        if costing == "auto":
            return {"summary": {"length": 30, "time": 1800}, "legs": [{
                "shape": encode6(P), "summary": {"length": 30, "time": 1800},
                "maneuvers": [{"instruction": "Начните", "type": 1, "begin_shape_index": 0},
                              {"instruction": "Направо", "type": 10, "begin_shape_index": 2},
                              {"instruction": "Прибыли", "type": 4, "begin_shape_index": 3}]}]}
        return {"summary": {"length": 20, "time": 1200}, "legs": [{
            "shape": encode6(P[1:]), "summary": {"length": 20, "time": 1200},
            "maneuvers": [{"instruction": "Начните2", "type": 1, "begin_shape_index": 0},
                          {"instruction": "Прибыли", "type": 4, "begin_shape_index": 2}]}]}

    async def trace_edges(self, shape, opts, costing="truck"):
        pts = decode_polyline6(shape)
        if costing == "auto" and len(pts) == 4:
            return [{"way_id": 1, "length": 10.0, "names": ["ul. Zakaz"], "coords": P[0:2],
                     "begin_shape_index": 0, "end_shape_index": 1},
                    {"way_id": 2, "length": 10.0, "names": ["DK19"], "coords": P[1:3],
                     "begin_shape_index": 1, "end_shape_index": 2},
                    {"way_id": 3, "length": 10.0, "names": ["DK19"], "coords": P[2:4],
                     "begin_shape_index": 2, "end_shape_index": 3}]
        return [{"way_id": 2, "length": 10.0, "names": ["DK19"], "coords": P[1:3]},
                {"way_id": 3, "length": 10.0, "names": ["DK19"], "coords": P[2:4]}]


BODY = {"origin": {"lat": 52.0, "lon": 17.0}, "destination": {"lat": 52.3, "lon": 17.3},
        "vehicle": {"weight_t": 40}, "toll": {"gvw_permitted_t": 40, "euro_class": 6}}


def test_relaxed_route_marks_forbidden_start(monkeypatch, tmp_path):
    ways = tmp_path / "w.json"; ways.write_text(json.dumps({"ways": {}}))
    restr = tmp_path / "r.json"; restr.write_text(json.dumps({"ways": {"1": {"hgv": "no"}}}))
    monkeypatch.setenv("TOLL_WAYS_PATH", str(ways))
    monkeypatch.setenv("TOLL_OVERRIDES_PATH", str(tmp_path / "none.json"))
    monkeypatch.setenv("RESTRICTED_WAYS_PATH", str(restr))
    from app.main import app
    with TestClient(app) as c:
        fake = FakeRelaxed()
        c.app.state.valhalla = fake
        r = c.post("/route", json=BODY)
        assert r.status_code == 200, r.text
        d = r.json()
        assert d["relaxed"] is True
        assert len(d["restricted"]) == 1 and d["restricted"][0]["kind"] == "forbidden"
        assert d["restricted"][0]["roads"] == ["ul. Zakaz"]
        assert [tuple(map(lambda x: round(x, 3), p)) for p in decode_polyline6(d["legs"][0]["shape"])] == P
        assert d["distance_km"] == 30.0  # 10 км «хвост» + 20 км грузовая середина
        texts = [m["instruction"] for m in d["legs"][0]["maneuvers"]]
        assert texts == ["Начните", "Прибыли"]
        assert any("Запрещено" in w for w in d["warnings"])
        gpx = c.post("/route/gpx", json=BODY).content.decode()
        assert "ЗАПРЕТ начало" in gpx


Q = [(52.0, 17.0), (52.1, 17.1), (52.2, 17.2), (52.3, 17.3)]
R = [(52.0, 17.0), (52.1, 17.3), (52.3, 17.3)]


class FakeDetour:
    """Концы разрешены, посередине запретное ребро; грузового пути нет, в обход есть."""
    def __init__(self):
        self.excludes = []

    async def status(self):
        return {}

    async def route(self, points, opts, language, costing="truck", exclude=None):
        if costing == "truck":
            raise ValhallaError(400, 442, "No path")
        self.excludes.append(exclude)
        pts = R if exclude else Q
        return {"summary": {"length": 30, "time": 1800}, "legs": [{
            "shape": encode6(pts), "summary": {"length": 30, "time": 1800}, "maneuvers": []}]}

    async def trace_edges(self, shape, opts, costing="truck"):
        pts = decode_polyline6(shape)
        if len(pts) == 4:
            return [{"way_id": 1, "length": 10.0, "coords": Q[0:2]},
                    {"way_id": 7, "length": 10.0, "names": ["Wiadukt"], "coords": Q[1:3]},
                    {"way_id": 3, "length": 10.0, "coords": Q[2:4]}]
        return [{"way_id": 4, "length": 15.0, "coords": R[0:2]},
                {"way_id": 5, "length": 15.0, "coords": R[1:3]}]


def test_detour_around_forbidden_middle(monkeypatch, tmp_path):
    ways = tmp_path / "w.json"; ways.write_text(json.dumps({"ways": {}}))
    restr = tmp_path / "r.json"; restr.write_text(json.dumps({"ways": {"7": {"h": 3.5}}}))
    monkeypatch.setenv("TOLL_WAYS_PATH", str(ways))
    monkeypatch.setenv("TOLL_OVERRIDES_PATH", str(tmp_path / "none.json"))
    monkeypatch.setenv("RESTRICTED_WAYS_PATH", str(restr))
    from app.main import app
    body = {**BODY, "destination": {"lat": 52.3, "lon": 17.3}}
    with TestClient(app) as c:
        fake = FakeDetour()
        c.app.state.valhalla = fake
        d = c.post("/route", json=body).json()
        assert d["relaxed"] is True and d["restricted"] == []
        assert len(decode_polyline6(d["legs"][0]["shape"])) == 3
        assert fake.excludes[-1] and len(fake.excludes[-1]) == 1
        assert abs(fake.excludes[-1][0][0] - 52.15) < 1e-6  # середина запретного ребра


def test_sign_text():
    kind, why, sign = check_way({"h": 3.5}, V)
    assert kind == "forbidden" and sign == "↕3.5 м"
    assert check_way({"hgv": "no"}, V)[2] == "✕"
