import copy
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "official" / "matching"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
pytest.importorskip("osmium")
pytest.importorskip("jsonschema")
import match_osm as mo  # noqa: E402
import validate_matching as vm  # noqa: E402
from test_diagnose import _xml  # noqa: E402

SCHEMA = json.loads((ROOT / "official" / "matching" / "osm_matching.schema.json").read_text("utf-8"))
T = [("highway", "trunk"), ("ref", "S99"), ("oneway", "yes")]


def J(name):
    return [("highway", "motorway_junction"), ("name", name)]


def _dual(junctions=(("Alfa", 1), ("Beta", 5), ("Gamma", 9)), back=True):
    """Две проезжие части в ~30 м друг от друга: на восток (узлы 1..11) и на запад (101..111)."""
    nodes = {k: (52.0, 20.0 + 0.01 * (k - 1), []) for k in range(1, 12)}
    for name, k in junctions:
        nodes[k] = (nodes[k][0], nodes[k][1], J(name))
    ways = [(10, list(range(1, 12)), T)]
    if back:
        nodes.update({100 + k: (52.0003, 20.0 + 0.01 * (k - 1), []) for k in range(1, 12)})
        ways.append((11, list(range(111, 100, -1)), T))
    return nodes, ways


def _official(tmp_path, rows):
    secs = [{"section_id": f"ITD-2026-02-01-{i:04d}", "order": i, "road_category": "S", "road_number": "S99",
             "start_point": a, "end_point": b, "name_as_in_source": f"{a} -- {b}", "length_m": m} for i, (a, b, m) in enumerate(rows, 1)]
    import hashlib
    h = hashlib.sha256(json.dumps(secs, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    doc = {"editions": [{"edition_id": "2026-02-01", "verification": {"content_sha256": h}, "sections": secs}]}
    p = tmp_path / "official.json"
    p.write_text(json.dumps(doc, ensure_ascii=False), "utf-8")
    return p, doc


def _run(tmp_path, rows, nodes, ways):
    pbf = tmp_path / "t.osm"
    pbf.write_text(_xml(nodes, ways), "utf-8")
    official, doc = _official(tmp_path, rows)
    before = official.read_bytes()
    out = mo.run(str(pbf), str(tmp_path / "out"), str(official))
    assert official.read_bytes() == before
    return out, doc


def _errors(out, doc):
    return {n: e for n, e in vm.validate(out, doc, SCHEMA) if e and n != "Ровно 1037 записей"}


SEC = 2740  # 4 шага по 0.01 градуса долготы на широте 52


def test_two_carriageways_are_matched_in_both_directions(tmp_path):
    nodes, ways = _dual()
    out, doc = _run(tmp_path, [("Węzeł Alfa", "Węzeł Beta", SEC), ("Węzeł Beta", "Węzeł Gamma", SEC)], nodes, ways)
    a, b = out["matches"]
    assert a["status"] == b["status"] == "MATCHED", (a["failure_reason"], b["failure_reason"])
    d = {x["direction"]: x for x in a["geometry"]["directions"]}
    assert d["A->B"]["way_ids"] == [10] and d["B->A"]["way_ids"] == [11] and a["geometry"]["way_ids"] == [10, 11]
    assert a["checks"]["sequence"] is True and a["checks"]["no_overlap"] is True
    assert a["source"]["sha256"] == out["osm_extract"]["sha256"] and a["source"]["obtained"]
    assert a["start"]["osm_objects"][0]["id"] == 1 and a["end"]["osm_objects"][0]["id"] == 5
    assert _errors(out, doc) == {}
    saved = json.loads((tmp_path / "out" / "osm_matching.json").read_text("utf-8"))
    assert saved == json.loads(json.dumps(out))
    assert (tmp_path / "out" / "reports" / "statistics.md").exists()


def test_only_one_direction_is_partial_not_matched(tmp_path):
    nodes, ways = _dual(back=False)
    out, doc = _run(tmp_path, [("Węzeł Alfa", "Węzeł Beta", SEC)], nodes, ways)
    r = out["matches"][0]
    assert r["status"] == "PARTIAL" and "только 1 из 2" in r["failure_reason"]
    assert _errors(out, doc) == {}


def test_unknown_name_stays_unmatched_and_is_listed(tmp_path):
    nodes, ways = _dual()
    out, doc = _run(tmp_path, [("Węzeł Alfa", "Węzeł Zzzz", SEC)], nodes, ways)
    r = out["matches"][0]
    assert r["status"] == "UNMATCHED" and r["geometry"] is None and r["failure_reason"]
    assert "ITD-2026-02-01-0001" in (tmp_path / "out" / "reports" / "no_geometry.csv").read_text("utf-8-sig")
    assert _errors(out, doc) == {}


def test_length_that_does_not_fit_is_never_matched(tmp_path):
    nodes, ways = _dual()
    out, doc = _run(tmp_path, [("Węzeł Alfa", "Węzeł Beta", 4500)], nodes, ways)
    assert out["matches"][0]["status"] in ("PARTIAL", "REVIEW")
    assert _errors(out, doc) == {}


def test_two_sections_on_the_same_road_piece_go_to_review(tmp_path):
    nodes, ways = _dual()
    nodes[101 + 0] = (52.0003, 20.0, [])
    out, doc = _run(tmp_path, [("Węzeł Alfa", "Węzeł Beta", SEC), ("Węzeł Alfa", "Węzeł Beta", SEC)], nodes, ways)
    assert {r["status"] for r in out["matches"]} == {"REVIEW"}
    assert "двойной учёт" in out["matches"][0]["failure_reason"]
    assert _errors(out, doc) == {}


def test_validator_catches_damaged_results(tmp_path):
    nodes, ways = _dual()
    out, doc = _run(tmp_path, [("Węzeł Alfa", "Węzeł Beta", SEC), ("Węzeł Beta", "Węzeł Gamma", SEC)], nodes, ways)

    def broken(change):
        x = copy.deepcopy(out)
        change(x)
        return _errors(x, doc)

    assert broken(lambda x: x["matches"].pop())["Связь с официальными участками: все section_id, в том же порядке"]
    assert broken(lambda x: x["matches"][0].update(status="UNMATCHED", failure_reason="x"))
    assert broken(lambda x: x["matches"][0].update(length_m=1))["Официальные поля не скопированы в сопоставление"]
    assert broken(lambda x: x["matches"][0]["source"].update(sha256="0" * 64))
    assert broken(lambda x: x["matches"][0]["geometry"]["directions"][0]["coordinates"].insert(1, [52.0, 21.0]))
    assert broken(lambda x: x["matches"][0]["geometry"]["directions"].pop())
    assert broken(lambda x: x["matches"][0].update(status="GOOD"))["JSON Schema"]


def test_length_inside_a_section_is_the_largest_reliable_value(tmp_path):
    nodes, ways = _dual()
    out, _ = _run(tmp_path, [("Węzeł Alfa", "Węzeł Beta", SEC)], nodes, ways)
    g = out["matches"][0]["geometry"]
    assert g["length_rule"] == "максимум из достоверных"
    assert g["found_length_m"] == max(d["found_length_m"] for d in g["directions"])


def test_free_gap_between_paid_sections_is_the_smallest_value(tmp_path):
    nodes, ways = _dual(junctions=(("Alfa", 1), ("Beta", 4), ("Gamma", 7), ("Delta", 10)))
    step = 2055  # 3 шага по 0.01 градуса долготы
    out, _ = _run(tmp_path, [("Węzeł Alfa", "Węzeł Beta", step), ("Węzeł Gamma", "Węzeł Delta", step)], nodes, ways)
    first = out["matches"][0]
    assert [m["status"] for m in out["matches"]] == ["MATCHED", "MATCHED"]
    gap = first["free_gap_after"]
    assert gap["length_m"] == min(gap["candidates_m"]) and 1900 < gap["length_m"] < 2200
    assert "free_gap_after" not in out["matches"][1]
