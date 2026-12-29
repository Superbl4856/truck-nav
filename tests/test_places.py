from api.app import places


def test_places_create_rename_list_delete(tmp_path):
    path=str(tmp_path/"saved"/"places.json")
    first=places.upsert(path,{"name":"Склад","lat":54.1,"lon":18.2})
    assert places.list_places(path)[0]["name"]=="Склад"
    renamed=places.upsert(path,{**first,"name":"Склад клиента"})
    assert renamed["id"]==first["id"]
    assert places.list_places(path)[0]["name"]=="Склад клиента"
    assert places.remove(path,first["id"])
    assert places.list_places(path)==[]


def test_places_reject_invalid_coordinates(tmp_path):
    import pytest
    with pytest.raises(ValueError):
        places.upsert(str(tmp_path/"places.json"),{"name":"Ошибка","lat":95,"lon":18})


def test_places_broken_file_is_kept_aside(tmp_path):
    path = tmp_path / "places.json"
    path.write_text("{не json", encoding="utf-8")
    places.upsert(str(path), {"name": "Склад", "lat": 54.1, "lon": 18.2})
    assert [p.read_text(encoding="utf-8") for p in tmp_path.glob("places.json.broken-*")] == ["{не json"]


def test_folders_import_and_delete(tmp_path):
    path = str(tmp_path / "places.json")
    rows = [{"layer": "стоянки TIR", "name": "Лес", "description": "Лес", "lat": "54.2", "lon": "16.6"},
            {"layer": "работа", "name": "A", "description": "<img src='x'/><br>ворота 2", "lat": "54.3", "lon": "18.7"},
            {"layer": "работа", "name": "B", "description": "", "lat": "54.3", "lon": "18.7"},
            {"layer": "работа", "name": "плохая", "lat": "x", "lon": "1"}]
    assert places.import_points(path, rows) == {"added": 2, "skipped": 0, "bad": 1, "twins": 1}
    assert places.import_points(path, rows) == {"added": 0, "skipped": 2, "bad": 1, "twins": 1}
    folders = {f["name"]: f for f in places.list_folders(path)}
    assert set(folders) == {"Стоянки TIR", "Работа"}
    assert len({f["color"] for f in folders.values()}) == 2
    assert [p["note"] for p in places.list_places(path)] == ["ворота 2", ""]
    renamed = places.upsert_folder(path, {"id": folders["Работа"]["id"], "name": "Порты"})
    assert renamed["id"] == folders["Работа"]["id"] and renamed["color"] == folders["Работа"]["color"]
    assert places.remove_folder(path, renamed["id"])
    assert "" in [p["folder"] for p in places.list_places(path)]
    assert len(places.list_places(path)) == 2


def test_points_file_formats():
    import io, zipfile, json, pytest
    from api.app.points_file import read_points
    gpx = ('<gpx xmlns="http://www.topografix.com/GPX/1/1"><wpt lat="54.1" lon="18.2">'
           '<name>A</name><type>работа</type></wpt></gpx>').encode()
    kml = ('<kml xmlns="http://www.opengis.net/kml/2.2"><Document><Folder><name>работа</name><Placemark>'
           '<name>A</name><Point><coordinates>18.2,54.1,0</coordinates></Point></Placemark></Folder></Document></kml>').encode()
    csv_ = "\ufefflayer,name,description,lat,lon\nработа,A,,54.1,18.2\n".encode()
    js = json.dumps([{"layer": "работа", "name": "A", "lat": "54.1", "lon": "18.2"}]).encode()
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("README.txt", "x"); z.writestr("a.gpx", gpx); z.writestr("all.json", js)
    for data in (gpx, kml, csv_, js, buf.getvalue()):
        row = read_points(data)[0]
        assert (row["layer"], row["name"], float(row["lat"]), float(row["lon"])) == ("работа", "A", 54.1, 18.2)
    for bad in (b"hello", b'{"a":1}', b"PK\x03\x04junk", b"<html></html>"):
        with pytest.raises(ValueError):
            read_points(bad)


def test_sync_newer_wins_and_deletion_travels(tmp_path):
    path = str(tmp_path / "places.json")
    old = places.upsert(path, {"name": "Склад", "lat": 54.1, "lon": 18.2})
    folder = places.upsert_folder(path, {"name": "Порты"})
    phone = [{**old, "name": "Склад (тел.)", "updated": old["updated"] + 5, "folder": folder["id"]},
             {"id": "p2", "name": "С телефона", "lat": 54.2, "lon": 18.3, "updated": 10},
             {"name": "без id", "lat": 1, "lon": 1}, "мусор"]
    res = places.sync(path, phone, [])
    assert [p["name"] for p in places.list_places(path)] == ["С телефона", "Склад (тел.)"]
    assert len(res["places"]) == 2 and res["folders"][0]["name"] == "Порты"
    import time; time.sleep(0.02)
    places.remove(path, old["id"])
    res = places.sync(path, phone, [{**folder, "deleted": True, "updated": folder["updated"] + 5}])
    assert [p["name"] for p in places.list_places(path)] == ["С телефона"]   # старая копия не воскрешает
    assert next(p for p in res["places"] if p["id"] == old["id"])["deleted"]
    assert places.list_folders(path) == []


def test_same_spot_is_not_saved_twice(tmp_path):
    import pytest
    path = str(tmp_path / "places.json")
    first = places.upsert(path, {"name": "Склад", "lat": 54.1, "lon": 18.2})
    with pytest.raises(ValueError, match="Склад"):
        places.upsert(path, {"name": "Копия", "lat": 54.10005, "lon": 18.2})
    places.upsert(path, {**first, "name": "Склад 2"})   # правка своего места разрешена
    places.upsert(path, {"name": "Рядом", "lat": 54.101, "lon": 18.2})
    res = places.sync(path, [{"id": "p9", "name": "С телефона", "lat": 54.1, "lon": 18.2, "updated": 5}], [])
    assert next(p for p in res["places"] if p["id"] == "p9")["deleted"]
    assert [p["name"] for p in places.list_places(path)] == ["Рядом", "Склад 2"]
