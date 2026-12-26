import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import diagnose_toll_sections as dg  # noqa: E402
from test_sections import _osm  # noqa: E402


def _run(tmp_path, sections, osm_text=None):
    osm = tmp_path / "t.osm"; osm.write_text(osm_text or _osm(), "utf-8")
    secs = tmp_path / "s.json"; secs.write_text(json.dumps({"sections": sections}), "utf-8")
    out = tmp_path / "out"
    assert dg.main([str(osm), str(secs), str(out)]) == 0
    return out


def _rows(out):
    import csv
    with open(out / "toll_diagnostics_sections.csv", encoding="utf-8-sig") as f:
        return list(csv.DictReader(f, delimiter=";"))


def _line_osm(roads: dict, extra: str = "") -> str:
    """Тестовая карта: каждая дорога — прямая линия с развязками. roads = {ref: (lat, [(имя, индекс узла)], relation?)}."""
    nodes, ways, nid, wid = [], [], 1000, 5000
    for ref, (lat, junctions, in_rel_only) in roads.items():
        ids = []
        for k in range(11):  # 11 узлов, шаг 0.01 градуса долготы = ~685 м
            nid += 1
            tag = ""
            for nm, idx in junctions:
                if idx == k:
                    tag = f'<tag k="highway" v="motorway_junction"/><tag k="name" v="{nm}"/>'
            nodes.append(f'<node id="{nid}" lat="{lat}" lon="{20 + 0.01 * k}">{tag}</node>')
            ids.append(nid)
        wid += 1
        t = '<tag k="highway" v="motorway"/><tag k="oneway" v="yes"/>' + ("" if in_rel_only else f'<tag k="ref" v="{ref}"/>')
        ways.append(f'<way id="{wid}">' + "".join(f'<nd ref="{i}"/>' for i in ids) + t + "</way>")
    return '<?xml version="1.0"?><osm version="0.6">' + "".join(nodes) + "".join(ways) + extra + "</osm>"


def test_road_graph_contains_only_that_roads_segments(tmp_path):
    """Граф S6 не должен подбирать отрезки S7, даже если они геометрически соединяют концы."""
    # S6 порвана: Alfa (узел 1) на одном куске... у неё нет узла Beta; рядом лежит S7 с обоими названиями
    text = _line_osm({"S6": (52.0, [("Alfa", 1)], False), "S7": (52.2, [("Alfa", 1), ("Beta", 6)], False)})
    out = _run(tmp_path, [{"road": "S6", "from": "Węzeł Alfa", "to": "Węzeł Beta", "m": 3425}], text)
    r = _rows(out)[0]
    assert r["verdict"] != "ОК" and r["verdict"] == "НЕТ НАЗВАНИЯ"   # S7-развязка Beta не засчитывается для S6
    assert "СПРАВКА" in (out / "toll_diagnostics.txt").read_text("utf-8") or r["any_ref"]
    assert "S7" in r["any_ref"]        # а в справочном общем графе альтернатива показана, но вердикт не ОК


def test_alternative_graph_never_gives_ok(tmp_path):
    text = _line_osm({"S6": (52.0, [("Alfa", 1)], False), "S7": (52.2, [("Alfa", 1), ("Beta", 6)], False)})
    out = _run(tmp_path, [{"road": "S6", "from": "Węzeł Alfa", "to": "Węzeł Beta", "m": 3425}], text)
    assert all(r["verdict"] != "ОК" for r in _rows(out))


def test_relation_membership_is_reported_separately(tmp_path):
    """Отрезок без своего ref, но в relation S6: берётся в граф S6, а в отчёте помечен «только по relation»."""
    nodes_ids = "".join(f'<member type="way" ref="5001" role=""/>' for _ in range(1))
    rel = f'<relation id="900"><tag k="type" v="route"/><tag k="route" v="road"/><tag k="ref" v="S6"/>{nodes_ids}</relation>'
    text = _line_osm({"S6": (52.0, [("Alfa", 1), ("Beta", 6)], True)}, rel)
    out = _run(tmp_path, [{"road": "S6", "from": "Węzeł Alfa", "to": "Węzeł Beta", "m": 3425}], text)
    r = _rows(out)[0]
    assert r["verdict"] == "ОК"
    assert "только по relation S6: 3.4" in r["membership"] and "свой ref=S6: 0.00" in r["membership"]


def test_known_roads_s5_s6_s7_in_one_map(tmp_path):
    """Три дороги в одной карте: у каждой свой граф и свои развязки, без перемешивания."""
    text = _line_osm({
        "S5": (52.0, [("Nowe Marzy", 1), ("Swiecie", 6)], False),
        "S6": (52.1, [("Gdynia Port", 1), ("Gdynia Chwarzno", 6)], False),
        "S7": (52.2, [("Gdansk Lipce", 1), ("Gdansk Port", 6)], False)})
    out = _run(tmp_path, [
        {"road": "S5", "from": "Węzeł Nowe Marzy", "to": "Węzeł Swiecie", "m": 3425},
        {"road": "S6", "from": "Węzeł Gdynia Port", "to": "Węzeł Gdynia Chwarzno", "m": 3425},
        {"road": "S7", "from": "Węzeł Gdansk Lipce", "to": "Węzeł Gdansk Port", "m": 3425},
        {"road": "S6", "from": "Węzeł Gdansk Lipce", "to": "Węzeł Gdansk Port", "m": 3425},  # чужие развязки
    ], text)
    assert [r["verdict"] for r in _rows(out)] == ["ОК", "ОК", "ОК", "НЕТ НАЗВАНИЯ"]


def test_diagnostics_report_files_and_verdicts(tmp_path):
    out = _run(tmp_path, [
        {"road": "S99", "from": "Węzeł Alfa", "to": "Węzeł Beta", "m": 2740},
        {"road": "S99", "from": "Węzeł Beta", "to": "Węzeł Gamma", "m": 5000},
        {"road": "S99", "from": "Węzeł Alfa", "to": "Węzeł Beta", "m": 9000},
    ])
    txt = (out / "toll_diagnostics.txt").read_text("utf-8")
    csv_text = (out / "toll_diagnostics_sections.csv").read_text("utf-8-sig")
    assert "НЕТ НАЗВАНИЯ" in txt and "Gamma" in txt
    verdicts = [r["verdict"] for r in _rows(out)]
    assert verdicts[0] == "ОК" and verdicts[1] == "НЕТ НАЗВАНИЯ" and verdicts[2] == "СОМНИТЕЛЬНО"
    assert (out / "toll_diagnostics_junctions.csv").exists()


def test_diagnostics_does_not_accept_half_length(tmp_path):
    out = _run(tmp_path, [{"road": "S99", "from": "Węzeł Alfa", "to": "Węzeł Beta", "m": 5480}])  # найдено ~2740 = 50%
    assert _rows(out)[0]["verdict"] == "СОМНИТЕЛЬНО"


def test_gap_is_reported_with_distance(tmp_path):
    text = _osm().replace('<way id="100"><nd ref="1"/><nd ref="2"/><nd ref="3"/><nd ref="4"/>',
                          '<way id="100"><nd ref="1"/><nd ref="2"/><nd ref="3"/>')
    text = text.replace('<way id="101"><nd ref="4"/><nd ref="5"/><nd ref="6"/><nd ref="7"/>',
                        '<way id="101"><nd ref="5"/><nd ref="6"/><nd ref="7"/>')
    # встречная проезжая часть тоже разорвана, чтобы пути в обе стороны не было
    text = text.replace('<way id="200"><nd ref="14"/><nd ref="13"/>', '<way id="200"><nd ref="13"/>')
    out = _run(tmp_path, [{"road": "S99", "from": "Węzeł Alfa", "to": "Węzeł Beta", "m": 2740}], text)
    txt = (out / "toll_diagnostics.txt").read_text("utf-8")
    assert "РАЗРЫВ" in txt and "разрыв" in txt


def _xml(nodes: dict, ways: list) -> str:
    """nodes: id -> (lat, lon, [(k, v)]); ways: [(id, [node ids], [(k, v)])]."""
    n = "".join(f'<node id="{i}" lat="{la}" lon="{lo}">' + "".join(f'<tag k="{k}" v="{v}"/>' for k, v in tg) + "</node>"
                for i, (la, lo, tg) in nodes.items())
    w = "".join(f'<way id="{i}">' + "".join(f'<nd ref="{x}"/>' for x in ids) +
                "".join(f'<tag k="{k}" v="{v}"/>' for k, v in tg) + "</way>" for i, ids, tg in ways)
    return '<?xml version="1.0"?><osm version="0.6">' + n + w + "</osm>"


def _line(count=11, lat=52.0, first=1):
    return {first + k: (lat, 20 + 0.01 * k, []) for k in range(count)}


def test_metres_are_counted_once_when_one_way_is_visited_twice(tmp_path):
    """Путь: way A, потом короткая перемычка B, потом снова way A. Каждый метр считается один раз."""
    nodes = {1: (52.0, 20.00, [("highway", "motorway_junction"), ("name", "Alfa")]),
             2: (52.0, 20.01, []), 3: (52.03, 20.015, []), 4: (52.0, 20.02, []),
             5: (52.0, 20.03, [("highway", "motorway_junction"), ("name", "Beta")]),
             9: (52.0, 20.015, [])}
    t = [("highway", "trunk"), ("ref", "S99")]
    text = _xml(nodes, [(10, [1, 2, 3, 4, 5], t), (11, [2, 9, 4], t)])
    out = _run(tmp_path, [{"road": "S99", "from": "Węzeł Alfa", "to": "Węzeł Beta", "m": 2055}], text)
    r = _rows(out)[0]
    own = float(r["membership"].split("свой ref=S99: ")[1].split(" км")[0]) * 1000
    assert abs(own - int(r["found_m"])) < 12       # метры по отрезкам = длина пути, без повторов
    assert 1900 < int(r["found_m"]) < 2200         # путь не раздут повторным учётом way A


def test_closer_place_wins_over_distant_junction(tmp_path):
    nodes = _line()
    nodes[100] = (52.0108, 20.01, [("highway", "motorway_junction"), ("name", "Alfa")])   # развязка в 1,2 км от дороги
    nodes[101] = (52.0005, 20.01, [("place", "village"), ("name", "Alfa")])                 # деревня у самой дороги
    nodes[6] = (52.0, 20.05, [("highway", "motorway_junction"), ("name", "Beta")])
    t = [("highway", "trunk"), ("ref", "S99")]
    text = _xml(nodes, [(10, list(range(1, 12)), t)])
    out = _run(tmp_path, [{"road": "S99", "from": "Węzeł Alfa", "to": "Węzeł Beta", "m": 2740}], text)
    r = _rows(out)[0]
    assert r["match_a"].startswith("place/") and int(r["snap_a"]) < 300
    assert r["verdict"] == "ОК"


def test_correct_crossing_is_chosen_among_several(tmp_path):
    """Дорога 77 пересекает S99 в двух местах (на 2 и на 3 шага от Beta). Берём то, что совпадает с официальной длиной,
    а не «первый узел» (он был бы на 2 шага и дал бы 1370 м)."""
    nodes = _line()
    nodes[5] = (52.0, 20.04, [("highway", "motorway_junction"), ("name", "Beta")])
    nodes[201] = (52.01, 20.02, [])
    nodes[202] = (52.01, 20.07, [])
    t = [("highway", "trunk"), ("ref", "S99")]
    c = [("highway", "primary"), ("ref", "77")]
    text = _xml(nodes, [(10, list(range(1, 12)), t), (20, [3, 201], c), (21, [8, 202], c)])
    out = _run(tmp_path, [{"road": "S99", "from": "Cross (skrzyżowanie z drogą nr 77)", "to": "Węzeł Beta", "m": 2055}], text)
    r = _rows(out)[0]
    assert abs(int(r["found_m"]) - 2055) < 30 and r["verdict"] == "ОК"
