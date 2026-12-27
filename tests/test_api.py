import gzip
import json

from fastapi.testclient import TestClient

from app.valhalla import ValhallaError


class FakeValhalla:
    def __init__(self, route_error=None):
        self.route_error = route_error
        self.last_options = None

    async def status(self):
        return {"version": "fake"}

    async def route(self, points, truck_options, language, costing="truck"):
        if self.route_error:
            raise self.route_error
        self.last_options = truck_options
        return {"summary": {"length": 120.5, "time": 5400},
                "legs": [{"shape": "abc", "summary": {"length": 120.5, "time": 5400},
                          "maneuvers": [{"instruction": "Поверните направо", "type": 10,
                                         "length": 1.2, "time": 60,
                                         "street_names": ["A2"], "begin_shape_index": 0}]}]}

    async def trace_edges(self, shape, truck_options, costing="truck"):
        return [{"way_id": 100, "length": 100.0, "road_class": "motorway", "names": ["A2"],
                 "coords": [(52.0, 18.0), (52.0, 18.1)]},
                {"way_id": 555, "length": 20.5, "road_class": "residential", "names": ["ul. X"]}]


def make_client(monkeypatch, tmp_path):
    ways = tmp_path / "w.json"
    ways.write_text(json.dumps({"ways": {"100": "AS"}}))
    monkeypatch.setenv("TOLL_WAYS_PATH", str(ways))
    monkeypatch.setenv("TOLL_OVERRIDES_PATH", str(tmp_path / "none.json"))
    monkeypatch.setenv("RESTRICTED_WAYS_PATH", str(tmp_path / "restr.json"))
    net = tmp_path / "net.json.gz"
    net.write_bytes(gzip.compress(json.dumps({"lines": [{"c": "AS", "p": [[52.0, 18.0], [52.0, 18.1]]}]}).encode()))
    monkeypatch.setenv("ETOLL_NET_PATH", str(net))
    from app.main import app
    return TestClient(app)


BODY = {"origin": {"lat": 52.4, "lon": 16.9}, "destination": {"lat": 50.06, "lon": 19.94},
        "vehicle": {"weight_t": 38, "height_m": 3.9, "width_m": 2.55},
        "toll": {"gvw_permitted_t": 40, "euro_class": 6}, "date": "2027-03-01"}


def test_route_with_toll(monkeypatch, tmp_path):
    with make_client(monkeypatch, tmp_path) as c:
        fake = FakeValhalla()
        c.app.state.valhalla = fake
        r = c.post("/route", json=BODY)
        assert r.status_code == 200
        data = r.json()
        assert data["distance_km"] == 120.5 and data["duration_min"] == 90.0
        assert data["toll"]["total"] == 58.0
        assert fake.last_options["weight"] == 38 and fake.last_options["height"] == 3.9


def test_no_route_returns_404(monkeypatch, tmp_path):
    with make_client(monkeypatch, tmp_path) as c:
        c.app.state.valhalla = FakeValhalla(ValhallaError(400, 442, "No path"))
        assert c.post("/route", json=BODY).status_code == 404


def test_validation(monkeypatch, tmp_path):
    with make_client(monkeypatch, tmp_path) as c:
        bad = {**BODY, "vehicle": {"height_m": 99}}
        assert c.post("/route", json=bad).status_code == 422


def test_index_page(monkeypatch, tmp_path):
    with make_client(monkeypatch, tmp_path) as c:
        r = c.get("/")
        assert r.status_code == 200 and "Truck Nav" in r.text


def test_saved_routes(monkeypatch, tmp_path):
    monkeypatch.setenv("SAVED_ROUTES_PATH", str(tmp_path / "s" / "routes.json"))
    with make_client(monkeypatch, tmp_path) as c:
        assert c.get("/routes").json() == []
        r = c.post("/routes", json={"name": "Гдыня-Познань", "request": BODY})
        assert r.status_code == 200
        rid = r.json()["id"]
        items = c.get("/routes").json()
        assert len(items) == 1 and items[0]["name"] == "Гдыня-Познань"
        assert items[0]["request"]["date"] is None
        assert c.delete(f"/routes/{rid}").status_code == 200
        assert c.delete(f"/routes/{rid}").status_code == 404
        assert c.get("/routes").json() == []


def test_app_file_and_map_info(monkeypatch, tmp_path):
    with make_client(monkeypatch, tmp_path) as c:
        c.app.state.valhalla = FakeValhalla()
        r = c.post("/route/app?name=Test", json=BODY)
        assert r.status_code == 200
        d = json.loads(r.content)
        assert d["format"] == "truck-nav-route" and d["name"] == "Test"
        assert d["vehicle"]["height_m"] == 3.9 and d["legs"][0]["maneuvers"][0]["instruction"]
        assert "verbal_pre" in d["legs"][0]["maneuvers"][0]
        assert "attachment" in r.headers["content-disposition"]
        assert c.get("/map/info").json()["available"] is False
        assert c.get("/map/poland.mbtiles").status_code == 404


def test_etoll_map_shows_the_same_network(monkeypatch, tmp_path):
    with make_client(monkeypatch, tmp_path) as c:
        assert c.get("/etoll").status_code == 200
        assert c.get("/etoll/data.json").json()["sections"][0]["lines"] == [[[52.0, 18.0], [52.0, 18.1]]]
