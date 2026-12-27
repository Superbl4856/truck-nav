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
