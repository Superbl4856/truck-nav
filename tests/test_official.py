import hashlib
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "official" / "itd"))
pytest.importorskip("pdfplumber")
import extract_official_sections as ex  # noqa: E402

DB = ROOT / "official" / "itd" / "official_toll_sections.json"
PDF = ROOT / "official" / "itd" / "source" / "list-of-toll-sections-in-e-toll-from-2026-02-01.pdf"
MATCH = ROOT / "official" / "matching" / "osm_matching.json"


def _db():
    return json.loads(DB.read_text("utf-8"))


def test_database_is_complete_and_ordered():
    ed = _db()["editions"][0]
    secs = ed["sections"]
    assert ed["edition_id"] == "2026-02-01" and ed["effective_from"] == "2026-02-01"
    assert len(secs) == 1037 and [s["order"] for s in secs] == list(range(1, 1038))
    assert sum(s["length_m"] for s in secs) == 5873768
    assert {s["road_category"] for s in secs} == {"A", "S", "G"}
    assert [sum(1 for s in secs if s["road_category"] == c) for c in "ASG"] == [150, 550, 337]
    assert len({s["section_id"] for s in secs}) == 1037
    assert all(s["source_page"] >= 1 for s in secs) and [s["source_page"] for s in secs] == sorted(s["source_page"] for s in secs)


def test_source_pdf_is_the_recorded_historical_copy_and_content_hash_matches():
    ed = _db()["editions"][0]
    assert ed["source"]["sha256"] == hashlib.sha256(PDF.read_bytes()).hexdigest()
    assert ed["verification"]["content_sha256"] == ex.content_hash(ed["sections"])
    assert ed["source"]["pages"] == 33


def test_extraction_is_reproducible(tmp_path):
    assert ex.main([str(PDF), str(tmp_path)]) == 0
    assert (tmp_path / "official_toll_sections.json").read_text("utf-8") == DB.read_text("utf-8")
    if json.loads(MATCH.read_text("utf-8"))["osm_extract"] is None:      # пока в репозитории пустая заготовка
        assert (tmp_path / "osm_matching.json").read_text("utf-8") == MATCH.read_text("utf-8")


def test_names_are_kept_as_in_pdf_not_normalised():
    by = {s["order"]: s for s in _db()["editions"][0]["sections"]}
    assert by[1]["name_as_in_source"] == "Węzeł Łódź Południe -- Węzeł Tuszyn" and by[1]["length_m"] == 10540
    assert "( skrzyżowanie" in by[324]["name_as_in_source"]          # пробел из PDF сохранён, не «исправлен»
    assert "ul . Ludowa" in by[325]["name_as_in_source"]
    assert "droga powiatową" in by[365]["name_as_in_source"]         # опечатка PDF сохранена


def test_row_continued_on_next_page_is_joined_and_flagged():
    s = {s["order"]: s for s in _db()["editions"][0]["sections"]}[236]
    assert s["name_as_in_source"].endswith("(skrzyżowanie z drogą powiatową nr 1977K)")
    assert s["verification_status"] == "OK" and s["source_page"] == 8
    assert any("Ручная проверка" in n for n in s["verification_notes"]) and s["start_point"] and s["end_point"]


def test_text_above_the_length_line_stays_with_its_own_row():
    """Текст в ячейке выровнен по центру: часть названия может стоять выше строки с длиной."""
    by = {s["order"]: s for s in _db()["editions"][0]["sections"]}
    assert by[237]["length_m"] == 760 and by[237]["name_as_in_source"].startswith("Myślenice, ul. Marszałka Józefa Piłsudskiego")


def test_manually_verified_rows_are_filled_and_keep_history():
    secs = _db()["editions"][0]["sections"]
    broken = [s["order"] for s in secs if " - - " in s["name_as_in_source"]]
    assert broken == [172, 186, 189, 242, 351, 359, 365, 482, 1012]
    for s in secs:
        if s["order"] in broken:
            assert f'{s["start_point"]} - - {s["end_point"]}' == s["name_as_in_source"]
            assert s["verification_status"] == "OK" and s["verification_notes"][0].startswith("Автоматическая проверка: ")
    assert not [s for s in secs if s["verification_status"] != "OK"]


def test_manual_review_stops_if_extracted_row_differs():
    rows = [{"page": 5, "length_raw": "10", "name_lines": ["X - - Y"], "category_raw": "G", "road_raw": "DK50",
             "continued_from_prev_page": False}]
    with pytest.raises(ValueError):
        ex.apply_manual_review(ex.build_sections(rows))


def test_validator_passes_and_catches_a_changed_value(tmp_path):
    import shutil
    import subprocess
    shutil.copytree(ROOT / "official", tmp_path / "official")
    cmd = [sys.executable, str(ROOT / "official" / "itd" / "verify_official_toll_sections.py"), "--root", str(tmp_path)]
    assert subprocess.run(cmd, capture_output=True).returncode == 0
    p = tmp_path / "official" / "itd" / "official_toll_sections.json"
    p.write_text(p.read_text("utf-8").replace("Węzeł Tuszyn", "Węzeł Tuszyń", 1), "utf-8")
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8")
    assert r.returncode == 1 and "[ERROR] content_sha256" in r.stdout


def test_build_sections_flags_bad_rows_without_fixing_them():
    rows = [{"page": 1, "length_raw": "1 200", "name_lines": ["A -- B"], "category_raw": "A", "road_raw": "A1", "continued_from_prev_page": False},
            {"page": 1, "length_raw": "10x", "name_lines": ["A B"], "category_raw": "Q", "road_raw": "S9 X", "continued_from_prev_page": False}]
    a, b = ex.build_sections(rows)
    assert a["length_m"] == 1200 and a["verification_status"] == "OK" and (a["start_point"], a["end_point"]) == ("A", "B")
    assert b["verification_status"] == "REVIEW" and b["length_m"] is None and b["start_point"] is None
    assert len(b["verification_notes"]) >= 3


def test_matching_skeleton_keeps_every_section_unmatched_and_has_no_official_data():
    m = json.loads(MATCH.read_text("utf-8"))
    if m["osm_extract"] is not None:
        pytest.skip("в файле уже настоящие результаты: их проверяет validate_matching.py")
    ids = [s["section_id"] for s in _db()["editions"][0]["sections"]]
    assert [x["section_id"] for x in m["matches"]] == ids
    assert {x["status"] for x in m["matches"]} == {"UNMATCHED"}
    assert all(x["failure_reason"] for x in m["matches"])
    assert not {"length_m", "name_as_in_source", "road_number"} & set(m["matches"][0])


def test_existing_truck_nav_files_are_not_touched_by_the_official_base():
    old = json.loads((ROOT / "scripts" / "toll_sections.json").read_text("utf-8"))["sections"]
    assert len(old) == 1037 and sum(s["m"] for s in old) == 5873768
    code = (ROOT / "scripts" / "resolve_toll_sections.py").read_text("utf-8") + (ROOT / "api" / "app" / "toll.py").read_text("utf-8")
    assert "official_toll_sections" not in code and "official/itd" not in code
