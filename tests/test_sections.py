import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import resolve_toll_sections as rs  # noqa: E402


def test_norm_and_anchor():
    assert rs.norm("Węzeł Łódź Retkinia") == "wezel lodz retkinia"
    assert rs.parse_anchor("Węzeł Wiskitki Rondo")[0] == ("junction", "Wiskitki")
    a = rs.parse_anchor("Srock, ul. Stawna (skrzyżowanie z drogą powiatową nr 2932E)")
    assert ("cross", "2932E") in a and a[-1] == ("place", "Srock")
    assert ("cross", "12") in rs.parse_anchor("Leokadiów (połączenie z drogą krajową nr 12)")
    assert ("cross", "484") in rs.parse_anchor("Kamieńsk (skrzyżowanie z drogą wojewódzką 484)")
    assert rs.parse_anchor("granica m. Częstochowa") == [("place", "Częstochowa")]


def test_runs_chain():
    secs = [{"road": "S1", "from": "B", "to": "C", "m": 2}, {"road": "S1", "from": "A", "to": "B", "m": 1},
            {"road": "S1", "from": "X", "to": "Y", "m": 5}]
    runs = rs.build_runs(secs)
    got = {(r["from"], r["to"], r["m"]) for r in runs}
    assert got == {("A", "C", 3), ("X", "Y", 5)}


def test_official_list_total():
    d = json.loads((Path(__file__).resolve().parents[1] / "scripts" / "toll_sections.json").read_text("utf-8"))
    assert len(d["sections"]) == 1037
    assert sum(s["m"] for s in d["sections"]) == 5873768
    assert {s["cat"] for s in d["sections"]} == {"A", "S", "G"}


def _osm():
    lon = lambda i: 20.0 + 0.01 * i  # шаг ≈ 685 м на широте 52
    L = []
    L.append('<?xml version="1.0"?><osm version="0.6">')
    for i in range(1, 8):  # попутная проезжая часть S99: узлы 1..7
        tag = ""
        if i == 2: tag = '<tag k="highway" v="motorway_junction"/><tag k="name" v="Alfa"/>'
        if i == 6: tag = '<tag k="highway" v="motorway_junction"/><tag k="name" v="Beta"/>'
        L.append(f'<node id="{i}" lat="52.0" lon="{lon(i)}">{tag}</node>')
    for i in range(1, 8):  # встречная: узлы 11..17
        tag = ""
        if i == 2: tag = '<tag k="highway" v="motorway_junction"/><tag k="name" v="Alfa"/>'
        if i == 6: tag = '<tag k="highway" v="motorway_junction"/><tag k="name" v="Beta"/>'
        L.append(f'<node id="{10 + i}" lat="52.0003" lon="{lon(i)}">{tag}</node>')
    for i in range(1, 6):  # двусторонняя DK77: узлы 21..25 на широте 52.1
        L.append(f'<node id="{20 + i}" lat="52.1" lon="{lon(i)}"/>')
    L.append('<node id="31" lat="52.1004" lon="20.01"><tag k="place" v="village"/><tag k="name" v="Dolna"/></node>')
    L.append('<node id="32" lat="52.1004" lon="20.05"><tag k="place" v="village"/><tag k="name" v="Gorna"/></node>')

    def way(i, nodes, tags):
        t = "".join(f'<tag k="{k}" v="{v}"/>' for k, v in tags.items())
        return f'<way id="{i}">' + "".join(f'<nd ref="{n}"/>' for n in nodes) + t + "</way>"

    m = {"highway": "motorway", "ref": "S99", "oneway": "yes"}
    L.append(way(100, [1, 2, 3, 4], m)); L.append(way(101, [4, 5, 6, 7], m))
    L.append(way(200, [14, 13, 12, 11], m)); L.append(way(201, [17, 16, 15, 14], m))
    L.append(way(300, [21, 22, 23], {"highway": "primary", "ref": "77"}))
    L.append(way(301, [23, 24, 25], {"highway": "primary", "ref": "77"}))
    L.append("</osm>")
    return "\n".join(L)


def test_resolve_on_synthetic_map(tmp_path):
    osm = tmp_path / "t.osm"; osm.write_text(_osm(), "utf-8")
    secs = tmp_path / "s.json"
    secs.write_text(json.dumps({"sections": [
        {"road": "S99", "from": "Węzeł Alfa", "to": "Węzeł Beta", "m": 2740},     # верная длина
        {"road": "S99", "from": "Węzeł Beta", "to": "Węzeł Gamma", "m": 5000},    # узла нет на карте
        {"road": "DK77", "from": "Dolna", "to": "Gorna", "m": 2740},              # по населённым пунктам
        {"road": "S99", "from": "Węzeł Alfa", "to": "Węzeł Beta", "m": 9000},     # длина не сходится
    ]}), "utf-8")
    out = tmp_path / "o.json"
    assert rs.main([str(osm), str(secs), str(out)]) == 0
    d = json.loads(out.read_text("utf-8"))
    status = {(r["road"], r["to"], r["official_m"]): r["status"] for r in d["report"]}
    assert status[("S99", "Węzeł Beta", 2740)] == "ок"   # цепочка не нашлась, отдельный участок нашёлся
    assert status[("S99", "Węzeł Gamma", 5000)] == "нет"
    assert status[("DK77", "Gorna", 2740)] == "ок"
    assert status[("S99", "Węzeł Beta", 9000)] == "проверить"
    # обе проезжие части S99 и обе половины DK77 окрашены
    assert {"100", "101", "200", "201"} <= set(d["ways"])
    assert {"300", "301"} <= set(d["ways"]) and all(d["ways"][k] == "GPG" for k in ("300", "301"))
    assert d["ways"]["100"] == "AS"
    assert d["resolved_m"] == 2740 * 2
    assert d["official_total_m"] == 2740 + 5000 + 2740 + 9000


def test_extra_section_without_official_length(tmp_path):
    osm = tmp_path / "t.osm"; osm.write_text(_osm(), "utf-8")
    secs = tmp_path / "s.json"
    secs.write_text(json.dumps({"sections": [], "extra_sections": [
        {"road": "S99", "from": "Węzeł Alfa", "to": "Węzeł Beta", "min_m": 2000, "max_m": 4000}]}), "utf-8")
    out = tmp_path / "o.json"
    assert rs.main([str(osm), str(secs), str(out)]) == 0
    d = json.loads(out.read_text("utf-8"))
    assert d["report"][0]["status"] == "без проверки" and d["report"][0]["unchecked"] is True
    assert {"100", "101", "200", "201"} <= set(d["ways"])
    assert d["resolved_m"] == 0  # в официальную сумму не входит
    secs.write_text(json.dumps({"sections": [], "extra_sections": [
        {"road": "S99", "from": "Węzeł Alfa", "to": "Węzeł Beta", "min_m": 100000, "max_m": 200000}]}), "utf-8")
    rs.main([str(osm), str(secs), str(out)])
    d = json.loads(out.read_text("utf-8"))
    assert d["report"][0]["status"] == "проверить" and not d["ways"]


def test_variants_expand_abbreviations():
    v = rs.variants("Tomaszów Maz. Południe")
    assert "tomaszow mazowiecki poludnie" in v and "tomaszow mazowiecka poludnie" in v
    assert "piotrkow trybunalski zachod" in rs.variants("Piotrków Tryb. Zachód")


def test_relation_members_prefix_and_abbreviation(tmp_path):
    lon = lambda i: 20.0 + 0.01 * i
    L = ['<?xml version="1.0"?><osm version="0.6">']
    for i in range(1, 8):
        tag = ""
        if i == 2: tag = '<tag k="highway" v="motorway_junction"/><tag k="name" v="Węzeł Piotrków Trybunalski Zachód"/>'
        if i == 6: tag = '<tag k="highway" v="motorway_junction"/><tag k="name" v="Tomaszów Mazowiecki"/>'
        L.append(f'<node id="{i}" lat="52.0" lon="{lon(i)}">{tag}</node>')
    m = '<tag k="highway" v="motorway"/><tag k="oneway" v="yes"/>'
    L.append(f'<way id="10"><nd ref="1"/><nd ref="2"/><nd ref="3"/><nd ref="4"/>{m}<tag k="ref" v="S88"/></way>')
    L.append(f'<way id="11"><nd ref="4"/><nd ref="5"/><nd ref="6"/><nd ref="7"/>{m}</way>')  # без собственного ref
    L.append('<relation id="90"><member type="way" ref="10" role=""/><member type="way" ref="11" role=""/>'
             '<tag k="type" v="route"/><tag k="route" v="road"/><tag k="ref" v="S88"/></relation>')
    L.append("</osm>")
    osm = tmp_path / "t.osm"; osm.write_text("\n".join(L), "utf-8")
    secs = tmp_path / "s.json"
    secs.write_text(json.dumps({"sections": [
        {"road": "S88", "from": "Węzeł Piotrków Tryb. Zachód", "to": "Węzeł Tomaszów Maz.", "m": 2740}]}), "utf-8")
    out = tmp_path / "o.json"
    rs.main([str(osm), str(secs), str(out)])
    d = json.loads(out.read_text("utf-8"))
    assert d["report"][0]["status"] == "ок", d["report"][0]
    assert {"10", "11"} <= set(d["ways"])


def test_failure_explains_reason(tmp_path):
    osm = tmp_path / "t.osm"; osm.write_text(_osm(), "utf-8")
    secs = tmp_path / "s.json"
    secs.write_text(json.dumps({"sections": [
        {"road": "S99", "from": "Węzeł Alfa", "to": "Węzeł Betta", "m": 2740}]}), "utf-8")
    out = tmp_path / "o.json"
    rs.main([str(osm), str(secs), str(out)])
    note = json.loads(out.read_text("utf-8"))["report"][0]["note"]
    assert "не найден конец" in note and "beta" in note


def test_intermediate_junctions_of_a_failed_chain_are_found(tmp_path):
    """Цепочка не сошлась по длине: участки решаются по одному, и им нужны промежуточные развязки."""
    text = _osm().replace('<node id="4" lat="52.0" lon="20.04"></node>',
                          '<node id="4" lat="52.0" lon="20.04"><tag k="highway" v="motorway_junction"/>'
                          '<tag k="name" v="Srodek"/></node>')
    assert "Srodek" in text
    osm = tmp_path / "t.osm"; osm.write_text(text, "utf-8")
    secs = tmp_path / "s.json"
    secs.write_text(json.dumps({"sections": [
        {"road": "S99", "from": "Węzeł Alfa", "to": "Węzeł Srodek", "m": 1371},
        {"road": "S99", "from": "Węzeł Srodek", "to": "Węzeł Beta", "m": 5000},   # общая длина цепочки неверна
    ]}), "utf-8")
    out = tmp_path / "o.json"
    rs.main([str(osm), str(secs), str(out)])
    d = json.loads(out.read_text("utf-8"))
    st = {r["to"]: r["status"] for r in d["report"]}
    assert st["Węzeł Srodek"] == "ок"


def test_reverse_direction_accepted_when_forward_has_no_path(tmp_path):
    osm = tmp_path / "t.osm"; osm.write_text(_osm(), "utf-8")
    secs = tmp_path / "s.json"
    # в списке участок записан «Beta → Alfa», а попутная проезжая часть идёт Alfa → Beta
    secs.write_text(json.dumps({"sections": [
        {"road": "S99", "from": "Węzeł Beta", "to": "Węzeł Alfa", "m": 2740}]}), "utf-8")
    out = tmp_path / "o.json"
    rs.main([str(osm), str(secs), str(out)])
    d = json.loads(out.read_text("utf-8"))
    assert d["report"][0]["status"] == "ок"
    assert d["resolved_m"] == 2740 and d["ways"]


def test_junction_pair_has_wider_tolerance():
    assert rs.tolerance(6727, ("junction", "junction")) > rs.tolerance(6727, ("cross", "cross"))


def test_chain_with_one_carriageway_is_split_into_sections(tmp_path):
    """Цепочка нашлась только по одной проезжей части: участки решаются по одному, чтобы покрасить обе."""
    osm = tmp_path / "t.osm"; osm.write_text(_osm(), "utf-8")
    secs = tmp_path / "s.json"
    secs.write_text(json.dumps({"sections": [
        {"road": "S99", "from": "Węzeł Alfa", "to": "Węzeł Beta", "m": 2740}]}), "utf-8")
    out = tmp_path / "o.json"
    rs.main([str(osm), str(secs), str(out)])
    d = json.loads(out.read_text("utf-8"))
    assert {"100", "101", "200", "201"} <= set(d["ways"])


def test_gap_in_road_number_is_bridged_by_unnumbered_link(tmp_path):
    """Номер S99 «рвётся» на развязке: между двумя кусками идёт съезд без номера."""
    text = _osm()
    text = text.replace('<way id="100"><nd ref="1"/><nd ref="2"/><nd ref="3"/><nd ref="4"/>',
                        '<way id="100"><nd ref="1"/><nd ref="2"/><nd ref="3"/>')
    text = text.replace('<way id="101"><nd ref="4"/><nd ref="5"/><nd ref="6"/><nd ref="7"/>',
                        '<way id="101"><nd ref="5"/><nd ref="6"/><nd ref="7"/>')
    text = text.replace("</osm>", '<way id="102"><nd ref="3"/><nd ref="4"/><nd ref="5"/>'
                        '<tag k="highway" v="motorway_link"/></way></osm>')
    osm = tmp_path / "t.osm"; osm.write_text(text, "utf-8")
    secs = tmp_path / "s.json"
    secs.write_text(json.dumps({"sections": [
        {"road": "S99", "from": "Węzeł Alfa", "to": "Węzeł Beta", "m": 2740}]}), "utf-8")
    out = tmp_path / "o.json"
    rs.main([str(osm), str(secs), str(out)])
    d = json.loads(out.read_text("utf-8"))
    assert d["report"][0]["status"] == "ок"
    assert {"100", "101", "102", "200", "201"} <= set(d["ways"])
    assert "съезды" in d["report"][0]["note"]


def test_adjacent_link_with_same_ref_is_painted(tmp_path):
    text = _osm().replace("</osm>",
        '<node id="40" lat="52.002" lon="20.03"/>'
        '<way id="150"><nd ref="3"/><nd ref="40"/><tag k="highway" v="motorway_link"/>'
        '<tag k="ref" v="S99"/><tag k="oneway" v="yes"/></way></osm>')
    osm = tmp_path / "t.osm"; osm.write_text(text, "utf-8")
    secs = tmp_path / "s.json"
    secs.write_text(json.dumps({"sections": [
        {"road": "S99", "from": "Węzeł Alfa", "to": "Węzeł Beta", "m": 2740}]}), "utf-8")
    out = tmp_path / "o.json"
    rs.main([str(osm), str(secs), str(out)])
    d = json.loads(out.read_text("utf-8"))
    assert "150" in d["ways"] and {"100", "101"} <= set(d["ways"])


def test_parallel_way_with_same_ref_is_painted(tmp_path):
    text = _osm().replace("</osm>",
        '<node id="41" lat="52.0004" lon="20.03"/><node id="42" lat="52.0004" lon="20.04"/>'
        '<way id="160"><nd ref="41"/><nd ref="42"/><tag k="highway" v="motorway"/><tag k="ref" v="S99"/></way>'
        '<node id="43" lat="52.0200" lon="20.03"/><node id="44" lat="52.0200" lon="20.04"/>'
        '<way id="161"><nd ref="43"/><nd ref="44"/><tag k="highway" v="motorway"/><tag k="ref" v="S99"/></way></osm>')
    osm = tmp_path / "t.osm"; osm.write_text(text, "utf-8")
    secs = tmp_path / "s.json"
    secs.write_text(json.dumps({"sections": [
        {"road": "S99", "from": "Węzeł Alfa", "to": "Węzeł Beta", "m": 2740}]}), "utf-8")
    out = tmp_path / "o.json"
    rs.main([str(osm), str(secs), str(out)])
    d = json.loads(out.read_text("utf-8"))
    assert "160" in d["ways"] and "161" not in d["ways"]  # 160 вплотную, 161 за 2 км
