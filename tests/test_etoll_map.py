import json
import sys
from pathlib import Path

from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "official" / "matching"))
import build_map as bm  # noqa: E402


def _official():
    secs = [{"section_id": f"ITD-2026-02-01-000{i}", "road_number": "S7", "road_category": "S", "start_point": "A",
             "end_point": "B", "name_as_in_source": "A -- B", "length_m": 1000} for i in (1, 2)]
    return {"editions": [{"edition_id": "2026-02-01", "sections": secs}]}


def test_line_only_from_real_geometry_never_between_points():
    matching = {"matches": [
        {"section_id": "ITD-2026-02-01-0001", "status": "REVIEW", "failure_reason": "x", "geometry": {
            "found_length_m": 990, "way_ids": [5], "directions": [{"coordinates": [[52, 20], [52, 20.005], [52, 20.01]]}]}},
        {"section_id": "ITD-2026-02-01-0002", "status": "UNMATCHED", "failure_reason": "разрыв", "geometry": None,
         "start": {"lat": 52.1, "lon": 20.1}, "end": {"lat": 52.2, "lon": 20.2}}]}
    a, b = bm.build(_official(), matching)["sections"]
    assert a["lines"] == [[[52, 20], [52, 20.01]]] and a["points"] == [] and a["name"] == "A -- B" and a["m"] == 1000
    assert b["lines"] == [] and b["points"] == [[52.1, 20.1], [52.2, 20.2]] and b["status"] == "UNMATCHED"


def test_simplify_keeps_bends():
    pts = [[52, 20], [52.001, 20.005], [52, 20.01]]
    assert bm.simplify(pts) == pts


def test_server_serves_map_screen_and_data_without_touching_planner(tmp_path, monkeypatch):
    from app import main
    client = TestClient(main.app)          # без lifespan: маршрутный сервер для этих страниц не нужен
    monkeypatch.setattr(main, "ETOLL_MAP_DIR", str(tmp_path))
    assert client.get("/etoll").status_code == 200 and "Платные участки e-TOLL" in client.get("/etoll").text
    assert client.get("/etoll-layer.js").status_code == 200
    assert client.get("/etoll/data.json").status_code == 404
    bm_out = tmp_path
    (tmp_path / "official.json").write_text(json.dumps(_official()), "utf-8")
    (tmp_path / "m.json").write_text(json.dumps({"matches": []}), "utf-8")
    assert bm.main([str(bm_out), "--matching", str(tmp_path / "m.json"), "--official", str(tmp_path / "official.json")]) == 0
    assert len(client.get("/etoll/data.json").json()["sections"]) == 2
    assert "UNMATCHED" in client.get("/etoll/unmatched.csv").content.decode("utf-8-sig")
    page = client.get("/").text
    assert 'src="/etoll-layer.js"' in page and 'map.on("click", e => addPoint(e.latlng));' in page


def test_one_run_matches_once_then_reuses_and_builds_map(tmp_path, capsys):
    import pytest
    pytest.importorskip("osmium")
    pytest.importorskip("jsonschema")
    import run_map
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from test_diagnose import _xml
    from test_matching import SEC, _dual, _official as synthetic
    nodes, ways = _dual()
    pbf = tmp_path / "t.osm"
    pbf.write_text(_xml(nodes, ways), "utf-8")
    official, _ = synthetic(tmp_path, [("Węzeł Alfa", "Węzeł Beta", SEC)])
    folder, mapdir = tmp_path / "m", tmp_path / "map"
    assert run_map.run(str(pbf), folder, mapdir, official) == 0
    data = json.loads((mapdir / "etoll.json").read_text("utf-8"))
    assert data["sections"][0]["status"] == "MATCHED" and len(data["sections"][0]["lines"]) == 2
    capsys.readouterr()
    assert run_map.run(str(pbf), folder, mapdir, official) == 0
    assert "повторно не считаю" in capsys.readouterr().out
