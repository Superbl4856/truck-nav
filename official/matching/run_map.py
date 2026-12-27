#!/usr/bin/env python3
"""Один запуск для карты: сопоставить (если ещё не сделано для этой карты OSM и этой версии программы), проверить, собрать.

Запуск: python official/matching/run_map.py карта.osm.pbf
"""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE))
import build_map  # noqa: E402
import match_osm  # noqa: E402
import validate_matching  # noqa: E402

CODE = [HERE / "match_osm.py", ROOT / "scripts" / "diagnose_toll_sections.py", ROOT / "scripts" / "resolve_toll_sections.py",
        ROOT / "official" / "itd" / "official_toll_sections.json"]


def code_hash() -> str:
    h = hashlib.sha256()
    for p in CODE:
        h.update(p.read_bytes().replace(b"\r\n", b"\n"))
    return h.hexdigest()


def is_current(folder: Path, pbf: str) -> bool:
    try:
        saved = json.loads((folder / "osm_matching.json").read_text("utf-8"))["osm_extract"]
        stamp = (folder / "reports" / "built_with.txt").read_text("utf-8").strip()
        return bool(saved) and stamp == code_hash() and saved["sha256"] == match_osm.file_sha256(pbf)
    except (OSError, ValueError, KeyError):
        return False


def run(pbf: str, folder: Path = HERE, mapdir: Path = ROOT / "data" / "etoll_map", official: Path = build_map.OFFICIAL) -> int:
    if is_current(folder, pbf):
        print("Сопоставление для этой карты уже есть, повторно не считаю.")
    else:
        match_osm.run(pbf, str(folder), str(official))
        (folder / "reports" / "built_with.txt").write_text(code_hash() + "\n", "utf-8")
    # проверка пишет свой отчёт; карту строим в любом случае, чтобы было что смотреть
    passed = validate_matching.main([str(folder), "--official", str(official)]) == 0
    build_map.main([str(mapdir), "--matching", str(folder / "osm_matching.json"), "--official", str(official)])
    if not passed:
        print("ВНИМАНИЕ: валидатор нашёл ошибки, смотрите official/matching/reports/validation_report.md")
    return 0


if __name__ == "__main__":
    sys.exit(run(sys.argv[1]))
