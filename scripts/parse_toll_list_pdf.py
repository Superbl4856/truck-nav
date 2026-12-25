#!/usr/bin/env python3
"""Разбирает официальный PDF «List of toll sections in e-TOLL from …» (Минфин/KAS) в JSON для
scripts/resolve_toll_sections.py.  Нужен pdftotext (пакет poppler-utils).

    python scripts/parse_toll_list_pdf.py list.pdf scripts/toll_sections.json
"""
import json
import re
import subprocess
import sys

ROW = re.compile(r"^\s{0,3}(\d{2,6})\s+(\S.*?)\s{2,}(A|S|GP|G)\s+(\S+)\s*$")
START = re.compile(r"^\s{0,3}\d{2,6}\s+\S")


def parse(pdf: str):
    txt = subprocess.run(["pdftotext", "-layout", pdf, "-"], capture_output=True, text=True, check=True).stdout
    rows, cur, bad = [], None, []
    for ln in txt.splitlines():
        s = ln.strip()
        if not s or "List of toll sections" in s or s.startswith(("Lenght", "(m)", "Source:")):
            continue
        m = ROW.match(ln)
        if m:
            cur = {"m": int(m[1]), "name": m[2].strip(), "cat": m[3], "road": m[4]}
            rows.append(cur)
        elif START.match(ln):
            bad.append(ln)
            cur = None
        elif cur is not None and len(ln) - len(ln.lstrip()) >= 4:
            cur["name"] += " " + s
        else:
            bad.append(ln)
    out = []
    for r in rows:
        name = re.sub(r"\s+", " ", r["name"])
        name = re.sub(r"\(\s+", "(", name)
        name = re.sub(r"\s+\)", ")", name)
        name = re.sub(r"\s\.", ".", name)
        name = re.sub(r"(?<=\s)-\s-(?=\s)", "--", name)
        parts = [p.strip() for p in name.split(" -- ")]
        if len(parts) != 2:
            bad.append("НЕ РАЗДЕЛИЛОСЬ: " + name)
            continue
        road = r["road"]
        out.append({"road": road, "cat": r["cat"], "from": parts[0], "to": parts[1], "m": r["m"]})
    return out, bad


if __name__ == "__main__":
    rows, bad = parse(sys.argv[1])
    print(len(rows), "участков,", sum(r["m"] for r in rows) / 1000, "км; необработанных строк:", len(bad))
    for b in bad[:10]:
        print("  ", b)
    json.dump({"source": "Ministerstwo Finansów / KAS: List of toll sections in e-TOLL from 1/02/2026 (полный список платных участков)",
               "effective": "2026-02-01", "sections": rows},
              open(sys.argv[2], "w", encoding="utf-8"), ensure_ascii=False, indent=0)
