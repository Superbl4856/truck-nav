import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import route_tests as rt  # noqa: E402


def enc(pts):
    out, prev = [], [0, 0]
    for p in pts:
        for axis in (0, 1):
            v = round(p[axis] * 1e6)
            d, prev[axis] = v - prev[axis], v
            d = ~(d << 1) if d < 0 else d << 1
            while d >= 0x20:
                out.append(chr((0x20 | (d & 0x1F)) + 63))
                d >>= 5
            out.append(chr(d + 63))
    return "".join(out)


def fake(road, app_km=None):
    def post(url, body):
        if url.endswith("/locate"):
            p = body["locations"][0]
            assert p["radius"] == p["search_cutoff"] == 20
            return 200, [{"edges": [{"correlated_lat": p["lat"], "correlated_lon": p["lon"], "way_id": 1}]}]
        a, b = (body["locations"][0], body["locations"][-1]) if "locations" in body else (None, None)
        if url.endswith("/trace_attributes"):
            return 200, {"edges": [{"names": [road], "length": fake.km, "way_id": 1}]}
        if url.startswith("V") and url.endswith("/route"):
            fake.km = rt.straight_km((a["lat"], a["lon"]), (b["lat"], b["lon"])) * 1.1
            return 200, {"trip": {"summary": {"length": fake.km}, "legs": [
                {"shape": enc([(a["lat"], a["lon"]), (b["lat"], b["lon"])]), "maneuvers": []}]}}
        return 200, {"distance_km": app_km or round(fake.km, 2)}
    return post


def test_six_routes_both_directions_and_report(tmp_path, monkeypatch):
    calls = fake("S7")
    monkeypatch.setattr(rt, "post", calls)
    res = rt.run("V", "A", tmp_path)
    assert [(x["name"], x["direction"]) for x in res] == [(n, d) for n in ("S7", "S5", "A2") for d in ("туда", "обратно")]
    assert res[0]["notes"] == [] and res[1]["from"] == res[0]["to"]
    assert "по дороге S5 только 0%" in res[2]["notes"][0]          # чужая дорога замечается
    assert (tmp_path / "route_report.md").read_text("utf-8").count("\n|") == 8


def test_app_building_a_different_path_is_reported(tmp_path, monkeypatch):
    monkeypatch.setattr(rt, "post", fake("S7", app_km=999))
    assert "другой путь" in rt.run("V", "A", tmp_path)[0]["notes"][0]
