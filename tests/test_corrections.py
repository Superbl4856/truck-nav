import json

from fastapi.testclient import TestClient

from app import corrections as corr
from app.models import Vehicle
from test_gpx import encode6

Q = [(52.0, 17.0), (52.1, 17.1), (52.2, 17.2), (52.3, 17.3)]


def test_deny_applies_only_if_truck_exceeds_sign():
    items = [
        {"id": "a", "lat": 52.1, "lon": 17.1, "kind": "deny", "sign": "height", "value": 3.9},
        {"id": "b", "lat": 52.2, "lon": 17.2, "kind": "deny", "sign": "weight", "value": 44.0},
        {"id": "c", "lat": 52.3, "lon": 17.3, "kind": "deny", "sign": "other", "value": None},
        {"id": "d", "lat": 52.4, "lon": 17.4, "kind": "allow", "sign": "other", "value": None},
        {"id": "e", "lat": 52.5, "lon": 17.5, "kind": "deny", "sign": "other", "value": None, "deleted": True},
    ]
    got = corr.denies(items, Vehicle(height_m=4.0, weight_t=40))
    assert got == [(52.1, 17.1), (52.3, 17.3)]  # 4.0 м > 3.9; 40 т < 44 т; «другое» всегда
    assert corr.denies(items, Vehicle(height_m=3.8, weight_t=40)) == [(52.3, 17.3)]
    assert corr.allows(items) == [(52.4, 17.4)]


def test_merge_newer_wins_and_tombstone(tmp_path):
    p = str(tmp_path / "c.json")
    base = {"id": "x", "lat": 52, "lon": 17, "kind": "deny", "sign": "height", "value": 3.9, "updated": 100}
    corr.merge(p, [base])
    corr.merge(p, [{**base, "value": 3.5, "updated": 50}])  # старее — игнор
    assert corr.load(p)[0]["value"] == 3.9
    corr.merge(p, [{**base, "deleted": True, "updated": 200}])
    assert corr.active(corr.load(p)) == [] and len(corr.load(p)) == 1
    assert corr.merge(p, [{"id": "bad", "lat": 999, "lon": 0, "kind": "deny"}])  # мусор отброшен
    assert len(corr.load(p)) == 1


def test_near_any_and_describe():
    assert corr.near_any([(52.0, 17.0), (52.0, 17.001)], [(52.0, 17.0005)], 100)
    assert not corr.near_any([(52.0, 17.0), (52.0, 17.001)], [(52.01, 17.0)], 100)
    assert corr.describe({"kind": "deny", "sign": "height", "value": 3.9, "note": ""}) == "нельзя: высота 3.9 м"


class FakeV:
    """truck: длинный маршрут (30 км), auto: короткий через точку (20 км)."""
    def __init__(self, alt_edges_way=7):
        self.excl = []
        self.alt_way = alt_edges_way

    async def status(self):
        return {}

    async def route(self, points, opts, language, costing="truck", exclude=None):
        self.excl.append((costing, exclude, len(points)))
        legs_n = len(points) - 1
        n = 30 if costing == "truck" else 10 * legs_n
        return {"summary": {"length": n, "time": n * 60}, "legs": [{
            "shape": encode6(Q), "summary": {"length": n / legs_n, "time": n * 60 / legs_n},
            "maneuvers": [{"instruction": "Начните", "type": 1, "begin_shape_index": 0},
                          {"instruction": "Прибыли", "type": 4, "begin_shape_index": 3}]}
            for _ in range(len(points) - 1)]}

    async def trace_edges(self, shape, opts, costing="truck"):
        way = self.alt_way if costing == "auto" else 1
        first = [Q[0], (52.1015, 17.1), Q[1]] if costing == "auto" else list(Q[:2])
        return [{"way_id": way, "length": 10.0, "names": ["x"], "coords": first},
                {"way_id": 8 if costing == "auto" else 1, "length": 10.0, "names": ["x"], "coords": list(Q[1:3])}]


BODY = {"origin": {"lat": 52.0, "lon": 17.0}, "destination": {"lat": 52.3, "lon": 17.3},
        "vehicle": {"weight_t": 40, "height_m": 4.0}, "toll": {"gvw_permitted_t": 40, "euro_class": 6}}


def _client(monkeypatch, tmp_path, corrections, restr_ways):
    ways = tmp_path / "w.json"; ways.write_text(json.dumps({"ways": {}}))
    restr = tmp_path / "r.json"; restr.write_text(json.dumps({"ways": restr_ways}))
    cp = tmp_path / "corr.json"; cp.write_text(json.dumps(corrections))
    monkeypatch.setenv("TOLL_WAYS_PATH", str(ways))
    monkeypatch.setenv("TOLL_OVERRIDES_PATH", str(tmp_path / "none.json"))
    monkeypatch.setenv("RESTRICTED_WAYS_PATH", str(restr))
    monkeypatch.setenv("CORRECTIONS_PATH", str(cp))
    from app.main import app
    return TestClient(app)


def test_deny_is_sent_as_exclude(monkeypatch, tmp_path):
    items = [{"id": "a", "lat": 52.15, "lon": 17.15, "kind": "deny", "sign": "height", "value": 3.9, "updated": 1},
             {"id": "b", "lat": 52.25, "lon": 17.25, "kind": "deny", "sign": "height", "value": 4.5, "updated": 1}]
    with _client(monkeypatch, tmp_path, items, {}) as c:
        f = FakeV(); c.app.state.valhalla = f
        d = c.post("/route", json=BODY).json()
        assert f.excl[0] == ("truck", [(52.15, 17.15)], 2)  # знак 4.5 м не касается грузовика 4.0 м
        assert any("Учтено ваших отметок" in w for w in d["warnings"])


def test_allow_uses_shorter_route_through_point(monkeypatch, tmp_path):
    items = [{"id": "a", "lat": 52.1015, "lon": 17.1, "kind": "allow", "sign": "other", "updated": 1}]
    # у карты ничего не запрещено на короткой дороге (way 7), кроме неё самой в «allow»-точке — разрешено
    with _client(monkeypatch, tmp_path, items, {"7": {"hgv": "no"}}) as c:
        f = FakeV(); c.app.state.valhalla = f
        d = c.post("/route", json=BODY).json()
        assert d["distance_km"] == 20.0
        assert any("проезжий" in w for w in d["warnings"])
        assert d["restricted"] == []


def test_allow_rejected_when_other_restriction_on_alt(monkeypatch, tmp_path):
    items = [{"id": "a", "lat": 52.1015, "lon": 17.1, "kind": "allow", "sign": "other", "updated": 1}]
    far = {"id": "z"}
    with _client(monkeypatch, tmp_path, items, {"7": {"hgv": "no"}}) as c:
        class F2(FakeV):
            async def trace_edges(self, shape, opts, costing="truck"):
                e = await super().trace_edges(shape, opts, costing)
                if costing == "auto":  # второе ребро далеко от точки «можно» и запрещено
                    e[1]["way_id"] = 7
                    e[1]["coords"] = [(52.25, 17.25), (52.3, 17.3)]
                return e
        c.app.state.valhalla = F2()
        d = c.post("/route", json=BODY).json()
        assert d["distance_km"] == 30.0
        assert not any("проезжий" in w for w in d["warnings"])


def test_sync_endpoints(monkeypatch, tmp_path):
    with _client(monkeypatch, tmp_path, [], {}) as c:
        it = {"id": "p1", "lat": 52.1, "lon": 17.1, "kind": "deny", "sign": "weight", "value": 7.5, "updated": 10}
        r = c.post("/corrections/sync", json={"items": [it]})
        assert r.status_code == 200 and r.json()[0]["id"] == "p1"
        assert len(c.get("/corrections").json()) == 1
        assert c.delete("/corrections/p1").status_code == 200
        assert c.get("/corrections").json() == []
        full = c.post("/corrections/sync", json={"items": []}).json()
        assert full[0]["deleted"] is True
        assert c.delete("/corrections/nope").status_code == 404


def test_restrictions_geojson_chains_and_labels():
    from app.restrict import restrictions_geojson, badge_label
    restr = {1: {"hgv": "no"}, 2: {"hgv": "no"}, 3: {"h": 3.5}, 4: {"w": 44}}
    geo = {1: [[52.0, 17.0], [52.0, 17.001]], 2: [[52.0, 17.001], [52.0, 17.002]],
           3: [[52.1, 17.0], [52.1, 17.001]], 4: [[52.2, 17.0], [52.2, 17.001]]}
    fc = restrictions_geojson(restr, geo, Vehicle(height_m=4.0, weight_t=40))
    lines = [f for f in fc["features"] if f["geometry"]["type"] == "LineString"]
    assert len(lines) == 2  # ways 1+2 склеены; way 4 (44 т > 40 т) не запрещён
    banned = next(f for f in lines if f["properties"]["label"] == "X")
    assert len(banned["geometry"]["coordinates"]) == 3
    assert {f["properties"]["role"] for f in fc["features"] if f["geometry"]["type"] == "Point"} == {"start", "end"}
    assert any(f["properties"]["label"] == "В3.5" for f in lines)
    assert [badge_label(x) for x in ("7.5 т", "↔2.2 м", "12 м", "8 т/ось", "dest")] == ["7.5т", "Ш2.2", "Д12", "О8", "дост"]
    assert len(restrictions_geojson(restr, geo, Vehicle(height_m=4.0), bbox=(17.0, 52.05, 17.01, 52.15))["features"]) == 3


def test_map_restrictions_endpoint(monkeypatch, tmp_path):
    ways = tmp_path / "w.json"; ways.write_text(json.dumps({"ways": {}}))
    restr = tmp_path / "r.json"; restr.write_text(json.dumps({"ways": {"1": {"hgv": "no"}}}))
    geo = tmp_path / "g.json"; geo.write_text(json.dumps({"ways": {"1": [[52.0, 17.0], [52.0, 17.1]]}}))
    monkeypatch.setenv("TOLL_WAYS_PATH", str(ways))
    monkeypatch.setenv("TOLL_OVERRIDES_PATH", str(tmp_path / "none.json"))
    monkeypatch.setenv("RESTRICTED_WAYS_PATH", str(restr))
    monkeypatch.setenv("RESTRICTED_GEO_PATH", str(geo))
    from app.main import app
    with TestClient(app) as c:
        d = c.get("/map/restrictions?weight_t=40").json()
        assert len(d["features"]) == 3
        assert c.get("/map/restrictions?bbox=1,2,3").status_code == 400


def test_segment_correction_path_and_exclude(monkeypatch, tmp_path):
    with _client(monkeypatch, tmp_path, [], {}) as c:
        f = FakeV(); c.app.state.valhalla = f
        seg = {"id": "s1", "lat": 52.0, "lon": 17.0, "lat2": 52.3, "lon2": 17.3, "kind": "deny",
               "sign": "other", "updated": 5}
        d = c.post("/corrections/sync", json={"items": [seg]}).json()
        got = next(x for x in d if x["id"] == "s1")
        assert len(got["path"]) == 4 and len(got["mids"]) == 2  # дорога между точками посчитана
        assert c.get("/corrections").json()[0]["path"]
        f.excl.clear()
        c.post("/route", json=BODY)
        assert f.excl[0][1] == [tuple(m) for m in got["mids"]]  # исключены рёбра всего участка


def test_watch_kind_and_weigh_points():
    from app.restrict import restrictions_geojson
    it = corr.clean({"id": "w", "lat": 52, "lon": 17, "kind": "watch", "sign": "height", "value": 3.0})
    assert it and it["kind"] == "watch"
    assert corr.denies([it], Vehicle()) == [] and corr.allows([it]) == []  # на маршруты не влияет
    assert corr.describe(it) == "контроль ITD"
    fc = restrictions_geojson({}, {}, Vehicle(), weigh=[
        {"lat": 52.0, "lon": 17.0, "itd": True, "name": "ITD"}, {"lat": 52.1, "lon": 17.1, "private": True},
        {"lat": 53.0, "lon": 18.0}])
    labels = [f["properties"]["label"] for f in fc["features"]]
    assert labels == ["ITD", "весы"]  # частные весы не показываем
    box = restrictions_geojson({}, {}, Vehicle(), bbox=(16.5, 51.5, 17.5, 52.5), weigh=[
        {"lat": 52.0, "lon": 17.0}, {"lat": 53.0, "lon": 18.0}])
    assert len(box["features"]) == 1


def test_hidden_map_sign_is_not_a_restriction():
    from api.app.restrict import check_edge, restricted_sections
    v = Vehicle()
    road = [(52.0, 17.0), (52.001, 17.0)]
    item = corr.clean({"id": "h", "lat": 52.0, "lon": 17.0, "kind": "hide", "label": "В3.5", "path": road})
    removed = corr.hides([item])
    assert corr.allows([item]) == [] and corr.denies([item], v) == []
    edge = {"way_id": 1, "coords": road, "length": 0.11}
    assert restricted_sections([edge], {1: {"h": 3.5}}, v, removed=removed) == []
    # другой знак на той же дороге остаётся
    assert check_edge({"h": 3.5, "w": 12}, road, v, removed)[2] == "12 т"
    # другая дорога с тем же знаком не затронута
    assert check_edge({"h": 3.5}, [(52.0, 17.01), (52.001, 17.01)], v, removed)[2] == "↕3.5 м"
    assert corr.clean({"id": "x", "lat": 52, "lon": 17, "kind": "hide"}) is None
