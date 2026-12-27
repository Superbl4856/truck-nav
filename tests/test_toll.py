from datetime import date

import pytest

from app.toll import compute_toll, load_tariffs, vehicle_keys

TARIFFS = load_tariffs("api/app/tariffs.yaml")
D2027, D2026 = date(2027, 3, 1), date(2026, 12, 20)


def edge(way_id, km, road_class="motorway", names=("A2",), toll=False):
    return {"way_id": way_id, "length": km, "road_class": road_class,
            "names": list(names), "toll": toll}


def test_truck_40t_euro6_motorway_2027():
    r = compute_toll([edge(1, 100)], {1: "AS"}, TARIFFS, 40, 6, on_date=D2027)
    assert r["total"] == 58.00 and r["toll_distance_km"] == 100.0


def test_same_trip_2026_tariff():
    r = compute_toll([edge(1, 100)], {1: "AS"}, TARIFFS, 40, 6, on_date=D2026)
    assert r["total"] == 56.00 and r["tariff_valid_from"] == "2026-02-01"


def test_mixed_roads_and_non_toll_edges_ignored():
    edges = [edge(1, 50), edge(2, 30, "primary", ("DK7",)), edge(3, 70, "residential", ("ul",))]
    r = compute_toll(edges, {1: "AS", 2: "GPG"}, TARIFFS, 40, 6, on_date=D2027)
    assert r["total"] == round(50 * 0.58 + 30 * 0.44, 2)
    assert r["toll_distance_km"] == 80.0


def test_consecutive_edges_of_same_road_are_merged():
    r = compute_toll([edge(1, 10), edge(1, 15)], {1: "AS"}, TARIFFS, 40, 6, on_date=D2027)
    assert len(r["sections"]) == 1 and r["sections"][0]["km"] == 25.0


def test_euro3_costs_more_than_euro6():
    a = compute_toll([edge(1, 100)], {1: "AS"}, TARIFFS, 40, 3, on_date=D2027)["total"]
    b = compute_toll([edge(1, 100)], {1: "AS"}, TARIFFS, 40, 6, on_date=D2027)["total"]
    assert a == 96.00 and a > b


def test_light_truck_class_lt12():
    r = compute_toll([edge(1, 100, "primary")], {1: "GPG"}, TARIFFS, 7.5, 3, on_date=D2027)
    assert r["total"] == 60.00 and r["vehicle_class"]["weight"] == "lt12"


def test_up_to_3_5t_free():
    r = compute_toll([edge(1, 100)], {1: "AS"}, TARIFFS, 3.5, 6, on_date=D2027)
    assert r["total"] == 0 and r["sections"] == []


def test_unverified_toll_edge_is_estimated_and_flagged():
    r = compute_toll([edge(9, 10, "primary", ("DK1",), toll=True)], {}, TARIFFS, 40, 6,
                     on_date=D2027)
    assert r["total"] == 4.40 and r["sections"][0]["verified"] is False
    assert any("оценочная" in w for w in r["warnings"])


def test_date_before_first_tariff_warns():
    r = compute_toll([edge(1, 10)], {1: "AS"}, TARIFFS, 40, 6, on_date=date(2025, 1, 1))
    assert any("ближайший" in w for w in r["warnings"])


@pytest.mark.parametrize("gvw,euro,zero,expected", [
    (40, 6, False, ("ge12", "euro5_6")), (12, 4, False, ("ge12", "euro4")),
    (11.9, 2, False, ("lt12", "euro0_2")), (40, 3, True, ("ge12", "euro5_6")),
])
def test_vehicle_keys(gvw, euro, zero, expected):
    assert vehicle_keys(gvw, euro, zero) == expected


def test_sections_get_shape_and_gap_splits_sections():
    from app.gpx import decode_polyline6
    e1 = {**edge(1, 10), "coords": [(52.0, 17.0), (52.1, 17.1)]}
    e2 = {**edge(1, 5), "coords": [(52.1, 17.1), (52.2, 17.2)]}
    gap = edge(9, 3, "residential", ("ul",))
    e3 = {**edge(1, 7), "coords": [(52.5, 17.5), (52.6, 17.6)]}
    r = compute_toll([e1, e2, gap, e3], {1: "AS"}, TARIFFS, 40, 6, on_date=D2027)
    assert len(r["sections"]) == 2
    a, b = r["sections"]
    assert a["km"] == 15.0 and len(decode_polyline6(a["shape"])) == 3
    assert decode_polyline6(b["shape"])[0] == (52.5, 17.5)
    assert r["total"] == round(22 * 0.58, 2)


def test_section_without_coords_has_no_shape():
    r = compute_toll([edge(1, 10)], {1: "AS"}, TARIFFS, 40, 6, on_date=D2027)
    assert r["sections"][0]["shape"] is None


def test_planned_expansion_warning():
    from datetime import date
    from app.toll import compute_toll, load_tariffs
    t = load_tariffs("api/app/tariffs.yaml")
    early = compute_toll([], {}, t, 40, 6, on_date=date(2027, 3, 1))
    late = compute_toll([], {}, t, 40, 6, on_date=date(2027, 3, 16))
    assert not any("880" in w for w in early["warnings"])
    assert any("880" in w for w in late["warnings"])


def test_private_operator_road_is_separate_and_free_of_etoll():
    edges = [edge(1, 50), edge(7, 30, names=("A1",)), edge(7, 20, names=("A1",)), edge(1, 10)]
    r = compute_toll(edges, {1: "AS", 7: "PRIVATE"}, TARIFFS, 40, 6, on_date=D2027)
    assert r["total"] == round(60 * 0.58, 2) and r["toll_distance_km"] == 60.0
    assert r["private_km"] == 50.0 and len(r["private_sections"]) == 1
    assert any("частного оператора" in w for w in r["warnings"])


def test_only_private_roads_are_taken_from_the_old_file(tmp_path):
    import json
    from app.toll import load_private_ways
    ex = tmp_path / "x.json"
    ex.write_text(json.dumps({"ways": {"2": "AS"}, "private": {"1": "GTC"}}))
    assert load_private_ways(str(ex)) == ({1: "PRIVATE"}, [])
    assert load_private_ways(str(tmp_path / "no.json"))[1]


def _net():
    from app.etoll_net import TollNet
    return TollNet({"lines": [{"c": "AS", "p": [[54.0, 18.0], [54.0, 18.1]], "id": "X", "road": "S7", "kind": "S",
                               "name": "A -- B", "m": 6500, "sure": True}]})


def test_toll_comes_from_the_network_lines_not_from_osm_tags():
    on = {**edge(5, 3, names=("S7",)), "coords": [(54.00005, 18.01), (54.00005, 18.05)]}
    crossing = {**edge(6, 1, names=("DK",), toll=True), "coords": [(53.995, 18.03), (54.005, 18.03)]}
    parallel = {**edge(7, 2, names=("ul",), toll=True), "coords": [(54.001, 18.01), (54.001, 18.05)]}
    r = compute_toll([on, crossing, parallel], {5: "PRIVATE"}, TARIFFS, 40, 6, on_date=D2027, net=_net())
    assert r["toll_distance_km"] == 3.0 and r["total"] == round(3 * 0.58, 2)
    assert r["sections"][0]["title"] == "A -- B" and r["private_km"] == 0


def test_private_road_off_the_network_stays_orange():
    e = {**edge(7, 2, names=("A1",)), "coords": [(52.0, 18.0), (52.1, 18.0)]}
    r = compute_toll([e], {7: "PRIVATE"}, TARIFFS, 40, 6, on_date=D2027, net=_net())
    assert r["private_km"] == 2.0 and r["total"] == 0


def test_shipped_network_covers_the_toll_roads():
    from app.etoll_net import TollNet
    net = TollNet.load()
    assert len(net.lines) == 2073 and len({x["id"] for x in net.lines if x.get("sure")}) > 950
    mid = net.lines[0]["p"]
    assert net.match(mid) is not None
