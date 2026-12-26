#!/usr/bin/env python3
"""Извлечение официального перечня участков e-TOLL (ITD) из PDF в official_toll_sections.json.

Источник: «List of toll sections in e-TOLL from 1/02/2026» (PDF, 33 страницы). PDF не изменяется.
Скрипт НЕ исправляет сомнительные значения: всё, что не удалось распознать надёжно, помечается review и попадает в отчёт.
Ничего из OSM не используется. Результат воспроизводим: одинаковый PDF -> побайтно одинаковые файлы.

Запуск:
    python official/itd/extract_official_sections.py            # пути по умолчанию
    python official/itd/extract_official_sections.py PDF OUT_DIR
Нужен pdfplumber (pip install pdfplumber). Если есть pdftotext, делается второй, независимый подсчёт строк.
"""
from __future__ import annotations

import csv
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from collections import Counter

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_PDF = os.path.join(HERE, "source", "list-of-toll-sections-in-e-toll-from-2026-02-01.pdf")
EDITION = {"edition_id": "2026-02-01", "document_title": "List of toll sections in e-TOLL from 1/02/2026",
           "document_date": None, "effective_from": "2026-02-01",
           "date_note": "Дата документа в PDF не указана; дата начала действия взята из названия «from 1/02/2026»."}
SCHEMA_VERSION = 1
# границы колонок по x (пункты PDF), определены по заголовку таблицы: Lenght | Name of road section | Road category | Road number
X_LEN_MAX, X_NAME_MIN, X_CAT_MIN, X_ROAD_MIN = 120.0, 125.0, 420.0, 470.0
EXPECTED_CATEGORIES = {"A": "motorways", "S": "expressways", "G": "trunkroads (national, provincial, county)"}
SEP = " -- "


def sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _rules(page) -> list[float]:
    """Горизонтальные границы строк таблицы: тонкие прямоугольники, которые вместе покрывают всю ширину таблицы (x 64..532)."""
    by_y: dict[float, list] = {}
    for r in page.rects:
        if r["bottom"] - r["top"] < 1.5 and r["x1"] - r["x0"] > 5:
            by_y.setdefault(round((r["top"] + r["bottom"]) / 2, 1), []).append(r)
    ys = sorted(y for y, rs_ in by_y.items() if min(r["x0"] for r in rs_) <= 66 and max(r["x1"] for r in rs_) >= 530)
    out: list[float] = []
    for y in ys:
        if not out or y - out[-1] > 1.0:
            out.append(y)
    return out


def extract_rows(pdf_path: str) -> tuple[list[dict], list[dict]]:
    """Возвращает (строки таблицы, пропущенные фрагменты страниц). Строки определяются по нарисованным границам ячеек,
    а не по межстрочным интервалам: текст в ячейке выровнен по центру, и часть названия может стоять ВЫШЕ строки с длиной."""
    import pdfplumber

    rows: list[dict] = []
    ignored: list[dict] = []
    with pdfplumber.open(pdf_path) as pdf:
        for pno, page in enumerate(pdf.pages, 1):
            rules = _rules(page)
            words = page.extract_words()
            if not rules:
                ignored.append({"page": pno, "top": 0, "text": "на странице нет границ таблицы: страница не разобрана"})
                continue
            bounds = rules + [page.height]
            above = [w for w in words if w["top"] < rules[0]]
            if above:
                ignored.append({"page": pno, "top": round(above[0]["top"], 1), "text": " ".join(w["text"] for w in sorted(above, key=lambda w: (round(w["top"]), w["x0"])))})
            for bi in range(len(rules)):
                y0, y1 = bounds[bi], bounds[bi + 1]
                bw = [w for w in words if y0 <= (w["top"] + w["bottom"]) / 2 < y1]
                if not bw:
                    continue
                text_all = " ".join(w["text"] for w in sorted(bw, key=lambda w: (round(w["top"]), w["x0"])))
                ln = [w for w in bw if w["x1"] <= X_LEN_MAX]
                if any(w["text"] == "Lenght" for w in bw) or (pno == 1 and bi == 0 and "category" in text_all and not ln):
                    ignored.append({"page": pno, "top": round(bw[0]["top"], 1), "text": text_all})
                    continue
                name = sorted((w for w in bw if X_NAME_MIN <= w["x0"] < X_CAT_MIN), key=lambda w: (round(w["top"] / 3), w["x0"]))
                cat = [w for w in bw if X_CAT_MIN <= w["x0"] < X_ROAD_MIN]
                road = [w for w in bw if w["x0"] >= X_ROAD_MIN]
                name_lines: list[str] = []
                last = None
                for w in name:
                    k = round(w["top"] / 3)
                    if k != last:
                        name_lines.append(w["text"])
                        last = k
                    else:
                        name_lines[-1] += " " + w["text"]
                if len(ln) == 1 and re.fullmatch(r"\d[\d ]*", ln[0]["text"]):
                    rows.append({"page": pno, "top": round(bw[0]["top"], 1), "length_raw": ln[0]["text"], "name_lines": name_lines,
                                 "category_raw": " ".join(w["text"] for w in cat), "road_raw": " ".join(w["text"] for w in road),
                                 "continued_from_prev_page": False})
                elif not ln and name_lines and not cat and not road and bi == 0 and rows and rows[-1]["page"] == pno - 1:
                    rows[-1]["name_lines"] += name_lines          # продолжение ячейки, разорванной границей страниц
                    rows[-1]["continued_from_prev_page"] = True
                else:
                    ignored.append({"page": pno, "top": round(bw[0]["top"], 1), "text": text_all})
    return rows, ignored


def build_sections(rows: list[dict]) -> list[dict]:
    sections = []
    for order, r in enumerate(rows, 1):
        notes = []
        name = " ".join(r["name_lines"])
        parts = name.split(SEP)
        start = end = None
        if len(parts) == 2 and all(p.strip() for p in parts):
            start, end = parts[0].strip(), parts[1].strip()
        else:
            notes.append(f"название не делится на начало и конец по « -- » (частей: {len(parts)})")
        try:
            length = int(r["length_raw"].replace(" ", ""))
        except ValueError:
            length = None
            notes.append(f"длина не распознана: «{r['length_raw']}»")
        if length is not None and not 1 <= length <= 200000:
            notes.append(f"подозрительная длина {length} м")
        cat, road = r["category_raw"].strip(), r["road_raw"].strip()
        if cat not in EXPECTED_CATEGORIES:
            notes.append(f"неизвестная категория «{cat}»")
        if not road or " " in road:
            notes.append(f"номер дороги не распознан: «{road}»")
        elif cat in ("A", "S") and not re.fullmatch(cat + r"\d+[A-Za-z]?", road):
            notes.append(f"номер дороги «{road}» не соответствует категории {cat}")
        if r["continued_from_prev_page"]:
            notes.append("строка продолжается на следующей странице: проверить вручную")
        sections.append({
            "section_id": f"ITD-{EDITION['edition_id']}-{order:04d}", "order": order,
            "road_category": cat, "road_number": road,
            "name_as_in_source": name, "start_point": start, "end_point": end, "length_m": length,
            "source_page": r["page"], "source_name_lines": r["name_lines"],
            "verification_status": "REVIEW" if notes else "OK", "verification_notes": notes})
    return sections


MANUAL_REVIEW = os.path.join(HERE, "manual_review_2026-02-01.json")


def apply_manual_review(sections: list[dict], path: str = MANUAL_REVIEW) -> list[dict]:
    """Накладывает решения ручной проверки по PDF поверх автоматического извлечения. Меняются только start_point, end_point,
    verification_status и verification_notes (прежние примечания остаются как история). Если извлечённая запись не та,
    что проверялась человеком, работа прерывается."""
    with open(path, encoding="utf-8") as f:
        review = json.load(f)
    by_order = {s["order"]: dict(s) for s in sections}
    for e in review["entries"]:
        s = by_order.get(e["order"])
        if not s or any(s[k] != e[k] for k in ("section_id", "name_as_in_source", "source_page")):
            raise ValueError(f"ручная проверка №{e['order']} не соответствует извлечённой записи")
        if "start_point" in e:
            s["start_point"], s["end_point"] = e["start_point"], e["end_point"]
        if not s["start_point"] or not s["end_point"]:
            raise ValueError(f"№{e['order']}: после ручной проверки нет начала или конца")
        s["verification_notes"] = ["Автоматическая проверка: " + n for n in s["verification_notes"]] + [e["note"]]
        s["verification_status"] = "OK"
    return [by_order[s["order"]] for s in sections]


def pdftotext_count(pdf_path: str) -> int | None:
    """Независимый подсчёт: сколько строк текста начинается с длины и содержит « -- » или категорию (через pdftotext -layout)."""
    if not shutil.which("pdftotext"):
        return None
    out = subprocess.run(["pdftotext", "-layout", pdf_path, "-"], capture_output=True, text=True, check=True).stdout
    return sum(1 for ln in out.splitlines() if re.match(r"^\s*\d[\d ]*\s{2,}\S", ln) and re.search(r"\s[ASG]\s+\S+\s*$", ln))


def content_hash(sections: list[dict]) -> str:
    return hashlib.sha256(json.dumps(sections, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()


def build_database(pdf_path: str) -> tuple[dict, list[dict], int | None]:
    rows, ignored = extract_rows(pdf_path)
    sections = apply_manual_review(build_sections(rows))
    with __import__("pdfplumber").open(pdf_path) as pdf:
        pages = len(pdf.pages)
    review = [s for s in sections if s["verification_status"] != "OK"]
    edition = dict(EDITION)
    edition.update({
        "source": {"file": "official/itd/source/" + os.path.basename(pdf_path), "sha256": sha256(pdf_path), "pages": pages,
                   "publisher_note": "PDF «Source: MF, KAS»; хранится как неизменяемый исторический источник"},
        "extraction": {"tool": "official/itd/extract_official_sections.py", "method": "pdfplumber, колонки по координатам x",
                       "manual_review": "official/itd/" + os.path.basename(MANUAL_REVIEW)},
        "verification": {"sections_total": len(sections), "sections_ok": len(sections) - len(review),
                         "sections_review": len(review), "total_length_m": sum(s["length_m"] or 0 for s in sections),
                         "content_sha256": content_hash(sections)},
        "sections": sections})
    db = {"schema_version": SCHEMA_VERSION,
          "description": "Официальные участки e-TOLL по редакциям ITD. Только данные документа, без OSM и результатов сопоставления.",
          "editions": [edition]}
    return db, ignored, pdftotext_count(pdf_path)


def compare_with_existing(sections: list[dict], existing_path: str) -> tuple[list[list], dict]:
    """Сверка с прежним scripts/toll_sections.json (только чтение). Возвращает (строки расхождений, сводка)."""
    try:
        old = json.load(open(existing_path, encoding="utf-8"))["sections"]
    except OSError:
        return [], {"available": False}
    diffs = []
    for i in range(max(len(old), len(sections))):
        a = sections[i] if i < len(sections) else None
        b = old[i] if i < len(old) else None
        if a is None or b is None:
            diffs.append([i + 1, "нет строки в " + ("PDF" if a is None else "toll_sections.json"), "", "", "", ""])
            continue
        for field, x, y in (("road", a["road_number"], b["road"]), ("category", a["road_category"], b["cat"]),
                            ("start", a["start_point"], b["from"]), ("end", a["end_point"], b["to"]),
                            ("length_m", a["length_m"], b["m"])):
            if x != y:
                diffs.append([i + 1, field, x, y, a["source_page"], a["name_as_in_source"]])
    return diffs, {"available": True, "existing_count": len(old), "differences": len(diffs),
                   "existing_total_m": sum(s["m"] for s in old)}


def write_reports(db: dict, initial: list[dict], ignored: list[dict], alt_count: int | None, out_dir: str, existing_path: str) -> None:
    ed = db["editions"][0]
    secs = ed["sections"]
    os.makedirs(out_dir, exist_ok=True)
    review = [s for s in secs if s["verification_status"] != "OK"]
    diffs, cmp_ = compare_with_existing(initial, existing_path)     # расхождения первоначального извлечения
    current = {s["order"]: s for s in secs}
    key = {"start": "start_point", "end": "end_point", "road": "road_number", "category": "road_category", "length_m": "length_m"}
    with open(os.path.join(out_dir, "review_list.csv"), "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow(["order", "section_id", "page", "road", "length_m", "name_as_in_source", "notes"])
        for s in review:
            w.writerow([s["order"], s["section_id"], s["source_page"], s["road_number"], s["length_m"], s["name_as_in_source"],
                        " | ".join(s["verification_notes"])])
    with open(os.path.join(out_dir, "diff_vs_toll_sections.csv"), "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow(["order", "field", "pdf_value", "toll_sections_json_value", "pdf_page", "pdf_name", "current_value", "explanation"])
        for d in diffs:
            now = current[d[0]][key[d[1]]]
            if d[2] is None and now == d[3]:
                why = "Разделитель « -- » разорван переносом строки; после ручной сверки с PDF значение заполнено и совпадает со старым файлом."
            elif now != d[3] and str(now).replace("( ", "(").replace(" .", ".") == d[3]:
                why = "В самом PDF есть лишний пробел; официальная база сохраняет написание PDF, старый файл пробел убрал."
            else:
                why = "Не разобрано: нужна ручная проверка."
            w.writerow(d + [now, why])
    cat = Counter(s["road_category"] for s in secs)
    km: Counter = Counter()
    for s in secs:
        km[s["road_category"]] += s["length_m"] or 0
    orders = [s["order"] for s in secs]
    pages = [s["source_page"] for s in secs]
    L = ["# Отчёт проверки полноты и точности: официальный перечень e-TOLL от 01.02.2026", "",
         f"Источник: `{ed['source']['file']}` (SHA-256 `{ed['source']['sha256']}`), страниц: {ed['source']['pages']}.", "",
         "## Итоги", "",
         f"- Участков извлечено: **{len(secs)}**",
         f"- Суммарная длина: **{ed['verification']['total_length_m']}** м ({ed['verification']['total_length_m'] / 1000:.3f} км)",
         f"- По категориям: " + ", ".join(f"{k}: {cat[k]} участков / {km[k] / 1000:.3f} км" for k in sorted(cat)),
         f"- Распознано надёжно (OK): {ed['verification']['sections_ok']}; требуют ручной проверки (REVIEW): {len(review)}",
         f"- Порядок: номера 1..{len(secs)} подряд без пропусков: {'да' if orders == list(range(1, len(secs) + 1)) else 'НЕТ'}; "
         f"страницы идут по неубыванию: {'да' if pages == sorted(pages) else 'НЕТ'}",
         f"- Независимый подсчёт через pdftotext: " + (f"{alt_count} строк, " + ("совпадает" if alt_count == len(secs) else f"**РАСХОЖДЕНИЕ с {len(secs)}**")
                                                   if alt_count is not None else "pdftotext недоступен, проверка пропущена"),
         "", "## Ручная проверка по PDF", "",
         "Завершена: записи " + ", ".join(str(s["order"]) for s in secs if any("Ручная проверка" in n for n in s["verification_notes"]))
         + " визуально сверены с PDF ITD (`manual_pdf_check.md`, решения: `../" + os.path.basename(MANUAL_REVIEW) + "`).",
         "Первоначальные результаты (1027 OK, 10 REVIEW) сохранены в файлах `*_initial.*`.",
         "", "## Сверка с прежним scripts/toll_sections.json (только чтение)", ""]
    if cmp_["available"]:
        now_diffs = compare_with_existing(secs, existing_path)[1]["differences"]
        L += [f"- Записей в toll_sections.json: {cmp_['existing_count']}; суммарная длина {cmp_['existing_total_m']} м",
              f"- Расхождений после ручной проверки: **{now_diffs}**",
              f"- Расхождений первоначального извлечения (дорога, категория, начало, конец, длина), строка в строку: **{cmp_['differences']}**"
              + (" — см. `diff_vs_toll_sections.csv`" if diffs else "")]
    else:
        L.append("- toll_sections.json недоступен")
    L += ["", "## Строки PDF, не вошедшие в таблицу (заголовки, подписи, примечания)", ""]
    L += [f"- стр. {x['page']}: {x['text']}" for x in ignored] or ["- нет"]
    L += ["", "## Участки для ручной проверки", ""]
    L += [f"- №{s['order']} (стр. {s['source_page']}) {s['road_number']} {s['name_as_in_source']}: {'; '.join(s['verification_notes'])}" for s in review] or ["- нет"]
    L += ["", "Значения автоматически не исправлялись: начало и конец заполнены только по решениям ручной проверки.", ""]
    with open(os.path.join(out_dir, "verification_report.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(L))


def write_matching_skeleton(db: dict, path: str) -> None:
    """Пустая структура сопоставления с OSM: каждый официальный участок присутствует со статусом UNMATCHED."""
    ed = db["editions"][0]
    recs = [{"section_id": s["section_id"], "edition_id": ed["edition_id"], "status": "UNMATCHED",
             "failure_reason": "сопоставление с OSM ещё не выполнялось", "start": None, "end": None, "geometry": None,
             "confidence": None, "method": None, "last_checked": None} for s in ed["sections"]]
    out = {"schema_version": SCHEMA_VERSION, "official_source": "official/itd/official_toll_sections.json",
           "osm_extract": None, "note": "Результаты сопоставления. Официальные данные здесь НЕ хранятся и не изменяются.",
           "matches": recs}
    with open(path, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
        f.write("\n")


def has_results(path: str) -> bool:
    """True, если в файле уже лежат настоящие результаты сопоставления: их повторное извлечение перезаписывать не должно."""
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f).get("osm_extract") is not None
    except (OSError, ValueError):
        return False


def main(argv=None) -> int:
    a = (argv if argv is not None else sys.argv[1:])
    a_given = len(a) > 1
    pdf = a[0] if a else DEFAULT_PDF
    out_dir = a[1] if len(a) > 1 else HERE
    repo = os.path.dirname(os.path.dirname(HERE))
    db, ignored, alt = build_database(pdf)
    os.makedirs(out_dir, exist_ok=True)
    with open(os.path.join(out_dir, "official_toll_sections.json"), "w", encoding="utf-8") as f:
        json.dump(db, f, ensure_ascii=False, indent=1)
        f.write("\n")
    write_reports(db, build_sections(extract_rows(pdf)[0]), ignored, alt, os.path.join(out_dir, "reports"), os.path.join(repo, "scripts", "toll_sections.json"))
    match_path = os.path.join(out_dir if a_given else os.path.join(repo, "official", "matching"), "osm_matching.json")
    if not has_results(match_path):
        write_matching_skeleton(db, match_path)
    v = db["editions"][0]["verification"]
    print(f"участков {v['sections_total']}, сумма {v['total_length_m']} м, REVIEW {v['sections_review']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
