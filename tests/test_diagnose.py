import json
from collections import defaultdict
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
    assert _rows(out)[0]["verdict"] == "РАЗРЫВ" and "зазор" in txt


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


# ------------------------------------------------------------ географическая достоверность (ТЗ диагностики)
T = [("highway", "trunk"), ("ref", "S99")]
J = lambda nm: [("highway", "motorway_junction"), ("name", nm)]


def _sec(frm, to, m, road="S99"):
    return {"road": road, "from": frm, "to": to, "m": m}


def test_same_name_in_two_regions_right_region_is_chosen(tmp_path):
    nodes = _line()
    nodes[2] = (52.0, 20.01, J("Alfa")); nodes[7] = (52.0, 20.06, J("Beta"))
    far = _line(lat=54.0, first=101)
    far[107] = (54.0, 20.06, J("Beta"))
    text = _xml({**nodes, **far}, [(10, list(range(1, 12)), T), (11, list(range(101, 112)), T)])
    r = _rows(_run(tmp_path, [_sec("Węzeł Alfa", "Węzeł Beta", 3425)], text))[0]
    assert r["verdict"] == "ОК" and abs(float(r["end_lat"]) - 52.0) < 0.01 and r["end_osm_id"] == "7"


def test_tarczyn_does_not_pick_objects_from_another_region(tmp_path):
    """«Tarczyn Północ» в OSM нет; в 222 км есть «Osiedle Północ» на той же S99. Привязывать к нему нельзя."""
    nodes = _line()
    nodes[2] = (52.0, 20.01, J("Alfa")); nodes[11] = (52.0, 20.10, J("Beta"))
    far = _line(lat=54.0, first=101)
    far[106] = (54.0, 20.05, J("Osiedle Północ"))
    text = _xml({**nodes, **far}, [(10, list(range(1, 12)), T), (11, list(range(101, 112)), T)])
    out = _run(tmp_path, [_sec("Węzeł Alfa", "Węzeł Tarczyn Północ", 3425), _sec("Węzeł Tarczyn Północ", "Węzeł Beta", 4795)], text)
    r = _rows(out)
    assert r[0]["verdict"] == "НЕТ ПРИВЯЗКИ" and r[0]["end_lat"] == ""
    assert r[1]["verdict"] == "НЕТ ПРИВЯЗКИ"
    assert "Osiedle Północ" in r[0]["rejected_alt"]


def test_junction_name_repeated_three_times_chooses_by_length(tmp_path):
    nodes = _line()
    nodes[1] = (52.0, 20.0, J("Alfa"))
    for k in (3, 6, 10):
        nodes[k] = (52.0, 20 + 0.01 * (k - 1), J("Wielki"))
    text = _xml(nodes, [(10, list(range(1, 12)), T)])
    out = _run(tmp_path, [_sec("Węzeł Alfa", "Węzeł Wielki", 3425)], text)
    r = _rows(out)[0]
    assert r["verdict"] == "ОК" and r["end_osm_id"] == "6"
    jr = (out / "toll_diagnostics_junctions.csv").read_text("utf-8-sig")
    assert jr.count("Wielki") >= 3 and "выбран" in jr


def test_junction_beats_place_only_when_closer_by_rank(tmp_path):
    nodes = _line()
    nodes[100] = (52.0013, 20.01, J("Alfa"))                              # развязка ~145 м от дороги
    nodes[101] = (52.0005, 20.01, [("place", "village"), ("name", "Alfa")])  # деревня 55 м, но надбавка 300 м
    nodes[6] = (52.0, 20.05, J("Beta"))
    text = _xml(nodes, [(10, list(range(1, 12)), T)])
    r = _rows(_run(tmp_path, [_sec("Węzeł Alfa", "Węzeł Beta", 2740)], text))[0]
    assert r["match_a"].startswith("junction/")


def test_ten_metre_gap_is_reported_as_gap_not_ok(tmp_path):
    nodes = {k: (52.0, 20 + 0.01 * k, []) for k in range(1, 6)}
    nodes.update({k: (52.0, 20 + 0.01 * (k - 6) + 0.0501 + 0.0001 * 0, []) for k in range(6, 11)})
    nodes[2] = (52.0, 20.02, J("Alfa")); nodes[9] = (52.0, 20.0801 + 0.0, J("Beta"))
    nodes[6] = (52.0, 20.05 + 0.00015, [])   # 10 м от узла 5 (20.05), но другой id
    for k in range(7, 11):
        nodes[k] = (52.0, 20.05 + 0.00015 + 0.01 * (k - 6), [])
    nodes[9] = (52.0, 20.05 + 0.00015 + 0.03, J("Beta"))
    text = _xml(nodes, [(10, [1, 2, 3, 4, 5], T), (11, [6, 7, 8, 9, 10], T)])
    r = _rows(_run(tmp_path, [_sec("Węzeł Alfa", "Węzeł Beta", 2740)], text))[0]
    assert r["verdict"] == "РАЗРЫВ" and 0 < int(r["gap_m"]) < 30 and r["gap_lat"] != ""
    assert "общего узла нет" in r["why"] and "#10" in r["why"] and "#11" in r["why"]


def test_junction_of_neighbouring_road_is_not_accepted(tmp_path):
    nodes = _line()
    other = _line(lat=52.001, first=101)
    other[102] = (52.001, 20.01, J("Alfa")); other[107] = (52.001, 20.06, J("Beta"))
    t2 = [("highway", "trunk"), ("ref", "S98")]
    text = _xml({**nodes, **other}, [(10, list(range(1, 12)), T), (11, list(range(101, 112)), t2)])
    r = _rows(_run(tmp_path, [_sec("Węzeł Alfa", "Węzeł Beta", 3425)], text))[0]
    assert r["verdict"] != "ОК" and r["verdict"] == "НЕТ ПРИВЯЗКИ" and "другой дороге" in r["rejected_alt"]


def test_straight_line_much_longer_than_official_rejects_pair(tmp_path):
    nodes = _line()
    nodes[2] = (52.0, 20.01, J("Alfa")); nodes[8] = (52.0, 20.07, J("Beta"))
    text = _xml(nodes, [(10, list(range(1, 12)), T)])
    r = _rows(_run(tmp_path, [_sec("Węzeł Alfa", "Węzeł Beta", 1000)], text))[0]
    assert r["verdict"] == "НЕТ ПРИВЯЗКИ" and r["start_lat"] == "" and "прямая" in r["rejected_alt"]


def test_name_without_city_with_right_coordinates_is_confirmed_by_geography(tmp_path):
    """OSM: «Chwarzno», официально «Gdynia Chwarzno». Другой конец надёжный, длина верная, привязка рядом: ОК, класс «подтверждено географией»."""
    nodes = _line()
    nodes[2] = (52.0, 20.01, J("Alfa")); nodes[7] = (52.0, 20.06, J("Chwarzno"))
    text = _xml(nodes, [(10, list(range(1, 12)), T)])
    r = _rows(_run(tmp_path, [_sec("Węzeł Alfa", "Węzeł Gdynia Chwarzno", 3425)], text))[0]
    assert r["verdict"] == "ОК" and r["conf_b"] == "подтверждено географией" and r["conf_a"] == "точное"


def test_name_without_city_without_any_geographic_support_is_doubtful(tmp_path):
    """Оба конца без города и соседей для проверки нет: подтверждать нечем, поэтому не ОК."""
    nodes = _line()
    nodes[2] = (52.0, 20.01, J("Alfa")); nodes[7] = (52.0, 20.06, J("Beta"))
    text = _xml(nodes, [(10, list(range(1, 12)), T)])
    r = _rows(_run(tmp_path, [_sec("Węzeł Gdynia Alfa", "Węzeł Gdynia Beta", 3425)], text))[0]
    assert r["verdict"] == "СОМНИТЕЛЬНО" and r["conf_a"] == r["conf_b"] == "не подтверждено"


def test_correct_name_in_wrong_region_is_not_bound(tmp_path):
    nodes = _line()
    nodes[2] = (52.0, 20.01, J("Alfa"))
    far = _line(lat=54.0, first=101); far[107] = (54.0, 20.06, J("Chwarzno"))
    text = _xml({**nodes, **far}, [(10, list(range(1, 12)), T), (11, list(range(101, 112)), T)])
    r = _rows(_run(tmp_path, [_sec("Węzeł Alfa", "Węzeł Gdynia Chwarzno", 3425)], text))[0]
    assert r["verdict"] == "НЕТ ПРИВЯЗКИ"


def _gap_map():
    nodes = {k: (52.0, 20 + 0.01 * k, []) for k in range(1, 6)}
    nodes[2] = (52.0, 20.02, J("Alfa"))
    for k in range(6, 11):
        nodes[k] = (52.0, 20.05 + 0.0006 + 0.01 * (k - 6), [])   # 46 м от узла 5, другой id
    nodes[9] = (52.0, 20.05 + 0.0006 + 0.03, J("Beta"))
    return _xml(nodes, [(10, [1, 2, 3, 4, 5], T), (11, [6, 7, 8, 9, 10], T)])


def test_gap_is_checked_in_graph_and_former_gaps_are_reported(tmp_path):
    secs = [_sec("Węzeł Alfa", "Węzeł Beta", 2740)]
    out = _run(tmp_path, secs, _gap_map())
    r = _rows(out)[0]
    assert r["verdict"] == "РАЗРЫВ" and r["probe_cause"].startswith("СЕТЬ") and 30 < int(r["gap_m"]) < 60
    out = _run(tmp_path, secs, _gap_map())          # второй запуск: первый CSV сохранён и попадает в «бывшие разрывы»
    assert (out / "toll_diagnostics_sections_prev.csv").exists()
    txt = (out / "toll_diagnostics_problems.txt").read_text("utf-8")
    assert "БЫВШИЕ РАЗРЫВЫ" in txt and "ПРОВЕРКА ДОРОЖНОГО ГРАФА" in txt and "исходные отрезки OSM вокруг разрыва" in txt
    assert "#10" in txt and "#11" in txt


def test_probe_separates_binding_failure_from_network_gap(tmp_path):
    """Дорога целая (связна), но концы по названию не привязались географически: причина — привязка, а не сеть."""
    nodes = _line()
    nodes[2] = (52.0, 20.01, J("Alfa")); nodes[7] = (52.0, 20.06, J("Beta"))
    text = _xml(nodes, [(10, list(range(1, 12)), T)])
    r = _rows(_run(tmp_path, [_sec("Węzeł Alfa", "Węzeł Beta", 1000)], text))[0]
    assert r["verdict"] == "НЕТ ПРИВЯЗКИ" and r["probe_cause"].startswith("ПРИВЯЗКА")


def test_path_by_another_road_is_not_an_alternative(tmp_path):
    nodes = _line()
    nodes[1] = (52.0, 20.0, J("Alfa")); nodes[6] = (52.0, 20.05, J("Beta"))
    side = {201: (52.00616, 20.02, []), 202: (52.01232, 20.02, []), 203: (52.01848, 20.02, J("Beta"))}
    text = _xml({**nodes, **side}, [(10, list(range(1, 12)), T), (20, [3, 201, 202, 203], [("highway", "trunk")])])
    rel = '<relation id="900"><tag k="type" v="route"/><tag k="route" v="road"/><tag k="ref" v="S99"/><member type="way" ref="20" role=""/></relation>'
    text = text.replace("</osm>", rel + "</osm>")
    r = _rows(_run(tmp_path, [_sec("Węzeł Alfa", "Węzeł Beta", 3425)], text))[0]
    assert r["verdict"] == "ОК" and r["ambig"] == ""


def test_two_carriageways_of_same_junction_are_not_ambiguity(tmp_path):
    r = _rows(_run(tmp_path, [{"road": "S99", "from": "Węzeł Alfa", "to": "Węzeł Beta", "m": 2740}]))[0]
    assert r["verdict"] == "ОК" and r["ambig"] == ""


def test_ambiguity_lists_every_alternative_with_ids_and_roads(tmp_path):
    nodes = _line()
    nodes[1] = (52.0, 20.0, J("Alfa"))
    nodes[6] = (52.0, 20.05, J("Beta")); nodes[7] = (52.0, 20.06, J("Beta"))
    text = _xml(nodes, [(10, list(range(1, 12)), T)])
    out = _run(tmp_path, [_sec("Węzeł Alfa", "Węzeł Beta", 3770)], text)
    txt = (out / "toll_diagnostics_problems.txt").read_text("utf-8")
    assert "АЛЬТЕРНАТИВА 1" in txt and "ref=S99" in txt and "id=7" in txt and "сдвиг от выбранного" in txt


def test_gdansk_report_has_object_dossier(tmp_path):
    nodes = _line()
    nodes[2] = (52.0, 20.01, J("Alfa"))
    text = _xml(nodes, [(10, list(range(1, 12)), T)])
    out = _run(tmp_path, [_sec("Węzeł Alfa", "Węzeł Beta", 2740)], text)
    txt = (out / "toll_diagnostics_gdansk_gdynia.txt").read_text("utf-8")
    assert "ДОСЬЕ ОБЪЕКТОВ" in txt and "объект 3009662301" in txt and "54.543047" in txt


def test_right_length_but_far_snap_is_not_ok(tmp_path):
    nodes = _line()
    nodes[100] = (52.0108, 20.01, J("Alfa")); nodes[101] = (52.0108, 20.06, J("Beta"))
    text = _xml(nodes, [(10, list(range(1, 12)), T)])
    r = _rows(_run(tmp_path, [_sec("Węzeł Alfa", "Węzeł Beta", 3425)], text))[0]
    assert r["verdict"] == "СОМНИТЕЛЬНО" and "далеко от дороги" in r["why"]


def test_two_distinct_plausible_places_make_it_ambiguous(tmp_path):
    nodes = _line()
    nodes[1] = (52.0, 20.0, J("Alfa"))
    nodes[6] = (52.0, 20.05, J("Beta")); nodes[7] = (52.0, 20.06, J("Beta"))   # 685 м друг от друга, обе по длине +-10%
    text = _xml(nodes, [(10, list(range(1, 12)), T)])
    r = _rows(_run(tmp_path, [_sec("Węzeł Alfa", "Węzeł Beta", 3770)], text))[0]
    assert r["verdict"] == "СОМНИТЕЛЬНО" and "неоднозначно" in r["why"]


def test_new_columns_prev_file_and_reports(tmp_path):
    out = _run(tmp_path, [{"road": "S99", "from": "Węzeł Alfa", "to": "Węzeł Beta", "m": 2740}])
    header = (out / "toll_diagnostics_sections.csv").read_text("utf-8-sig").splitlines()[0].split(";")
    for c in ("start_lat", "end_osm_id", "rejected_alt", "path_ways", "gap_m", "geo", "verdict"):
        assert c in header
    assert (out / "toll_diagnostics_gdansk_gdynia.txt").exists() and (out / "toll_diagnostics_changes.txt").exists()
    # старый файл без колонки geo сохраняется как _prev, и сравнение его видит
    old = out / "toll_diagnostics_sections.csv"
    old.write_text("road;from;to;official_m;verdict;match_a;match_b\nS99;Węzeł Alfa;Węzeł Beta;2740;СОМНИТЕЛЬНО;x;y\n", "utf-8-sig")
    osm = tmp_path / "t.osm"; secs = tmp_path / "s.json"
    assert dg.main([str(osm), str(secs), str(out)]) == 0
    assert (out / "toll_diagnostics_sections_prev.csv").exists()
    assert "СОМНИТЕЛЬНО -> ОК" in (out / "toll_diagnostics_changes.txt").read_text("utf-8")


def test_other_road_variant_is_reported_as_rejected_alternative(tmp_path):
    nodes = _line()
    nodes[1] = (52.0, 20.0, J("Alfa")); nodes[6] = (52.0, 20.05, J("Beta"))
    side = {201: (52.00616, 20.02, []), 202: (52.01232, 20.02, []), 203: (52.01848, 20.02, J("Beta"))}
    text = _xml({**nodes, **side}, [(10, list(range(1, 12)), T), (20, [3, 201, 202, 203], [("highway", "trunk")])])
    rel = '<relation id="900"><tag k="type" v="route"/><tag k="route" v="road"/><tag k="ref" v="S99"/><member type="way" ref="20" role=""/></relation>'
    out = _run(tmp_path, [_sec("Węzeł Alfa", "Węзeł Beta".replace("з", "z"), 3425)], text.replace("</osm>", rel + "</osm>"))
    assert "с собственным ref S99" in (out / "toll_diagnostics_problems.txt").read_text("utf-8")


# ------------------------------------------------------------ замечания ревью: build_context, choose_pair, reliable, probe, junction_rows
def _osm_from(tmp_path, text):
    f = tmp_path / "m.osm"; f.write_text(text, "utf-8")
    return dg.read_all(str(f), {"S99"}, set())


def test_build_context_uses_far_end_of_neighbour_sections(tmp_path):
    """Предыдущий участок заканчивается в нашем начале, значит опора для нашего начала — НАЧАЛО предыдущего (from);
    следующий начинается в нашем конце, опора — КОНЕЦ следующего (to). Проверяем на цепочке X-Y-Z-W."""
    nodes = _line()
    for nm, k in (("X", 1), ("Y", 3), ("Z", 6), ("W", 9)):
        nodes[k] = (52.0, 20 + 0.01 * (k - 1), J(nm))
    osm = _osm_from(tmp_path, _xml(nodes, [(10, list(range(1, 12)), T)]))
    secs = [_sec("Węzeł X", "Węzeł Y", 1370), _sec("Węzeł Y", "Węzeł Z", 2055), _sec("Węzeł Z", "Węzeł W", 2055)]
    ctx = dg.build_context(secs, osm, dg.build_index(osm), {}, defaultdict(set))
    (P, D, txt), = ctx["nb"][1]["from"]
    assert txt == "Węzeł X" and D == 1370 and abs(P[1] - 20.0) < 1e-6          # дальний конец предыдущего: его from
    (P, D, txt), = ctx["nb"][1]["to"]
    assert txt == "Węzeł W" and D == 2055 and abs(P[1] - 20.08) < 1e-6         # дальний конец следующего: его to
    assert ctx["nb"][0]["from"] == [] and [x[2] for x in ctx["nb"][0]["to"]] == ["Węzeł Z"]
    assert [x[2] for x in ctx["nb"][2]["from"]] == ["Węzeł Y"] and ctx["nb"][2]["to"] == []


def test_choose_pair_alternatives_keep_their_own_route(tmp_path):
    """Три конца Beta: прямо и на двух ответвлениях. У каждой альтернативы должен быть её собственный путь, а не
    результат последнего цикла."""
    def way(i, pts, oneway=0):
        return {"id": i, "hw": "trunk", "ref": "S99", "rel_ref": [], "rel_ids": [], "name": "", "oneway": oneway,
                "ids": [n for n, _, _ in pts], "own_toks": {"S99"}, "rel_toks": set(), "toks": {"S99"}, "nodes": pts}
    main = [(k, 52.0, 20 + 0.01 * (k - 1)) for k in range(1, 7)]
    north = [(3, 52.0, 20.02), (21, 52.00616, 20.02), (22, 52.01232, 20.02), (23, 52.01848, 20.02)]
    south = [(3, 52.0, 20.02), (31, 51.99384, 20.02), (32, 51.98768, 20.02), (33, 51.98152, 20.02)]
    ways = [way(1, main), way(2, north), way(3, south)]
    g = dg.Graph(ways)
    osm = {"all": {w["id"]: w for w in ways}}
    mk = lambda n, r: {"node": n, "rank": r, "name": f"n{n}", "lat": 0, "lon": 0}
    pc = dg.choose_pair(g, [mk(1, 0)], [mk(6, 0), mk(23, 0), mk(33, 0)], 3425, osm, "S99")
    expected = {6: {1}, 23: {1, 2}, 33: {1, 3}}
    assert pc["best"] and len(pc["alts"]) == 2
    chosen = pc["best"][2]["node"]
    for ca, cb, d, res in pc["alts"] + [(pc["best"][1], pc["best"][2], pc["best"][4], pc["best"][3])]:
        ways_used = set(res[0][1][1])
        assert ways_used == expected[cb["node"]], (cb["node"], ways_used)
    assert {x[1]["node"] for x in [(0, a[1]) for a in pc["alts"]]} | {chosen} == {6, 23, 33}


def test_name_without_city_confirmed_by_neighbours_becomes_reliable_anchor(tmp_path):
    nodes = _line()
    nodes[1] = (52.0, 20.0, J("Alfa")); nodes[4] = (52.0, 20.03, J("Beta")); nodes[8] = (52.0, 20.07, J("Gamma"))
    osm = _osm_from(tmp_path, _xml(nodes, [(10, list(range(1, 12)), T)]))
    secs = [_sec("Węzeł Alfa", "Węzeł Gdynia Beta", 2055), _sec("Węzeł Gdynia Beta", "Węzeł Gamma", 2740)]
    ctx = dg.build_context(secs, osm, dg.build_index(osm), {}, defaultdict(set))
    P = ctx["refpt"][("S99", dg.rs.norm("Węzeł Gdynia Beta"))]
    assert P is not None and abs(P[1] - 20.03) < 1e-6


def test_name_without_city_far_from_neighbours_is_not_a_reliable_anchor(tmp_path):
    nodes = _line()
    nodes[1] = (52.0, 20.0, J("Alfa")); nodes[8] = (52.0, 20.07, J("Gamma"))
    far = _line(lat=54.0, first=101); far[104] = (54.0, 20.03, J("Beta"))
    osm = _osm_from(tmp_path, _xml({**nodes, **far}, [(10, list(range(1, 12)), T), (11, list(range(101, 112)), T)]))
    secs = [_sec("Węzeł Alfa", "Węzeł Gdynia Beta", 2055), _sec("Węzeł Gdynia Beta", "Węzeł Gamma", 2740)]
    ctx = dg.build_context(secs, osm, dg.build_index(osm), {}, defaultdict(set))
    assert ctx["refpt"][("S99", dg.rs.norm("Węzeł Gdynia Beta"))] is None


def test_probe_takes_ten_best_candidates_not_first_ten(tmp_path):
    osm = _osm_from(tmp_path, _xml({k: (52.0, 20 + 0.01 * (k - 1), []) for k in range(1, 16)}, [(10, list(range(1, 16)), T)]))
    cache: dict = {}
    mk = lambda node, snap, oid, kind="junction": {"kind": kind, "cls": "точное", "name": "A", "lat": 52.0, "lon": 20.0, "ref": "",
                                                    "snap": snap, "node": node, "osm_id": oid, "q": "A", "status": "допустим",
                                                    "reason": "", "gated": False, "neigh_checked": 0, "neigh_d": None}
    A = [mk(k, 1000.0, 900 + k) for k in range(1, 12)] + [mk(12, 5.0, 912)]       # лучший — двенадцатый в списке
    B = [mk(15, 5.0, 915)]
    row = {"A": {"log": A}, "B": {"log": B}}
    out = dg.graph_probe({"road": "S99", "from": "A", "to": "B", "m": 2055}, row, osm, cache, dg.Graph([]), {})
    assert "id=912" in "\n".join(out["lines"])


def _jlog(status, reason, snap=100):
    return {"kind": "junction", "q": "Wielki", "osm_id": 5, "name": "Wielki", "cls": "точное", "lat": 54.4, "lon": 18.4, "ref": "53",
            "snap": snap, "neigh_d": 700, "status": status, "reason": reason}


def test_junction_rows_prefers_chosen_status_over_earlier_rejection():
    r1 = {"road": "S6", "from": "A", "to": "B", "A": {"log": [_jlog("отклонён", "далеко от соседа")]}, "B": {"log": []}}
    r2 = {"road": "S6", "from": "B", "to": "C", "A": {"log": [_jlog("выбран", "")]}, "B": {"log": []}}
    for rows in ([r1, r2], [r2, r1]):
        (row,) = dg.junction_rows(rows)
        assert row[10] == "да" and row[11] == "выбран"
        assert "отклонён" in row[12] and "далеко от соседа" in row[12] and "A -> B" in row[12]
