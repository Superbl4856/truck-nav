#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
Independent validator for the official ITD e-TOLL dataset.

This script is READ-ONLY regarding source data.
It never modifies the official JSON, source PDF or Truck Nav files.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import sys
from collections import Counter
from pathlib import Path
from datetime import datetime, timezone


EXPECTED = {
    "edition_id": "2026-02-01",
    "sections_total": 1037,
    "sections_ok": 1037,
    "sections_review": 0,
    "total_length_m": 5_873_768,
    "category_counts": {"A": 150, "G": 337, "S": 550},
    "source_sha256": (
        "238a4f6e1209703e1ce54a43fbc7c634"
        "135f65b4d99573f1ef0dab9f62911218"
    ),
}

EXPECTED_REVIEW_ORDERS: set[int] = set()

MANUALLY_VERIFIED_ORDERS = {
    172, 186, 189, 236, 242,
    351, 359, 365, 482, 1012,
}

REVIEW_CSV_COLUMNS = {
    "order", "section_id", "page", "road", "length_m",
    "name_as_in_source", "notes",
}

REQUIRED_FIELDS = {
    "section_id",
    "order",
    "road_category",
    "road_number",
    "name_as_in_source",
    "start_point",
    "end_point",
    "length_m",
    "source_page",
    "source_name_lines",
    "verification_status",
    "verification_notes",
}


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load_json(path: Path) -> dict:
    with path.open("r", encoding="utf-8") as stream:
        return json.load(stream)


def check(condition: bool, message: str, errors: list[str]) -> None:
    if condition:
        print(f"[OK] {message}")
    else:
        print(f"[ERROR] {message}")
        errors.append(message)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Read-only validator of official ITD e-TOLL data"
    )
    parser.add_argument(
        "--root",
        default=None,
        help="Project root. By default detected automatically."
    )
    args = parser.parse_args()

    script_dir = Path(__file__).resolve().parent
    project_root = (
        Path(args.root).resolve()
        if args.root
        else script_dir.parent.parent
    )

    official_dir = project_root / "official" / "itd"
    json_path = official_dir / "official_toll_sections.json"
    pdf_path = (
        official_dir / "source" /
        "list-of-toll-sections-in-e-toll-from-2026-02-01.pdf"
    )
    review_path = official_dir / "reports" / "review_list.csv"
    report_dir = official_dir / "reports"

    report_dir.mkdir(parents=True, exist_ok=True)

    errors: list[str] = []
    warnings: list[str] = []
    results: list[str] = []

    print("=" * 68)
    print("INDEPENDENT ITD e-TOLL DATABASE VALIDATION")
    print("=" * 68)
    print(f"Project root: {project_root}")

    check(json_path.is_file(), "Official JSON exists", errors)
    check(pdf_path.is_file(), "Original ITD PDF exists", errors)
    check(review_path.is_file(), "Review CSV exists", errors)

    if not json_path.is_file():
        print("Cannot continue without official JSON.")
        return 2

    try:
        data = load_json(json_path)
    except Exception as exc:
        print(f"[FATAL] Cannot parse JSON: {exc}")
        return 2

    check(isinstance(data, dict), "JSON root is an object", errors)
    check(data.get("schema_version") == 1, "Schema version is 1", errors)

    editions = data.get("editions")
    check(
        isinstance(editions, list) and len(editions) >= 1,
        "At least one edition exists",
        errors,
    )

    if not isinstance(editions, list) or not editions:
        return 2

    edition = next(
        (
            item for item in editions
            if item.get("edition_id") == EXPECTED["edition_id"]
        ),
        None,
    )

    check(
        edition is not None,
        "Edition 2026-02-01 exists",
        errors,
    )

    if edition is None:
        return 2

    sections = edition.get("sections")
    check(isinstance(sections, list), "Sections is a list", errors)

    if not isinstance(sections, list):
        return 2

    verification = edition.get("verification", {})
    source = edition.get("source", {})

    check(
        len(sections) == EXPECTED["sections_total"],
        f"Section count = {EXPECTED['sections_total']}",
        errors,
    )

    orders = []
    ids = []
    lengths = []
    categories = Counter()
    statuses = Counter()
    review_orders = set()
    osm_field_sections = 0

    for index, section in enumerate(sections, start=1):
        if not isinstance(section, dict):
            errors.append(f"Section at index {index} is not an object")
            continue

        missing = REQUIRED_FIELDS - set(section.keys())
        if missing:
            errors.append(
                f"Section {index}: missing fields {sorted(missing)}"
            )

        order = section.get("order")
        section_id = section.get("section_id")
        length = section.get("length_m")
        category = section.get("road_category")
        status = section.get("verification_status")

        orders.append(order)
        ids.append(section_id)

        if isinstance(length, int) and not isinstance(length, bool):
            lengths.append(length)
        else:
            errors.append(f"Section {index}: invalid length_m")

        categories[category] += 1
        statuses[status] += 1

        if status == "REVIEW":
            review_orders.add(order)

        if section.get("source_page") is not None:
            page = section["source_page"]
            if not isinstance(page, int) or not 1 <= page <= 33:
                errors.append(
                    f"Section {index}: invalid source_page {page}"
                )

        if status not in {"OK", "REVIEW"}:
            errors.append(
                f"Section {index}: invalid verification_status {status}"
            )

        if category not in {"A", "S", "G"}:
            errors.append(
                f"Section {index}: invalid road_category {category}"
            )

        if not isinstance(section.get("name_as_in_source"), str):
            errors.append(f"Section {index}: invalid source name")

        if not isinstance(section.get("source_name_lines"), list):
            errors.append(f"Section {index}: source_name_lines is not a list")

        # Official dataset must not contain OSM matching data.
        forbidden_keys = {
            "osm_id", "osm_way_id", "osm_relation_id",
            "geometry", "coordinates", "matched",
            "match_status", "osm_geometry",
        }
        present_forbidden = forbidden_keys.intersection(section.keys())
        if present_forbidden:
            osm_field_sections += 1
            errors.append(
                f"Section {index}: OSM fields found: "
                f"{sorted(present_forbidden)}"
            )

    check(
        orders == list(range(1, len(sections) + 1)),
        "Order is continuous from 1 to N",
        errors,
    )

    check(
        len(ids) == len(set(ids)),
        "All section_id values are unique",
        errors,
    )

    check(
        sum(lengths) == EXPECTED["total_length_m"],
        "Total length equals 5,873,768 metres",
        errors,
    )

    check(
        dict(categories) == EXPECTED["category_counts"],
        "Category counts: A=150, G=337, S=550",
        errors,
    )

    check(
        statuses["OK"] == EXPECTED["sections_ok"],
        "OK count equals 1037",
        errors,
    )

    check(
        statuses["REVIEW"] == EXPECTED["sections_review"],
        "REVIEW count equals 0",
        errors,
    )

    check(
        review_orders == EXPECTED_REVIEW_ORDERS,
        "No REVIEW entries remain",
        errors,
    )

    filled = {
        s.get("order") for s in sections
        if isinstance(s, dict) and s.get("start_point") and s.get("end_point")
    }
    check(
        MANUALLY_VERIFIED_ORDERS <= filled,
        "All ten manually verified entries have start and end points",
        errors,
    )

    check(
        osm_field_sections == 0,
        "No OSM geometry or identifiers in official sections",
        errors,
    )

    canonical = json.dumps(
        sections,
        ensure_ascii=False,
        sort_keys=True
    ).encode("utf-8")

    actual_content_sha256 = hashlib.sha256(canonical).hexdigest()

    check(
        actual_content_sha256 == verification.get("content_sha256"),
        "content_sha256 matches official sections",
        errors,
    )

    check(
        verification.get("sections_total") == len(sections),
        "JSON verification.sections_total matches actual records",
        errors,
    )

    check(
        verification.get("sections_ok") == statuses["OK"],
        "JSON verification.sections_ok matches actual records",
        errors,
    )

    check(
        verification.get("sections_review") == statuses["REVIEW"],
        "JSON verification.sections_review matches actual records",
        errors,
    )

    check(
        verification.get("total_length_m") == sum(lengths),
        "JSON verification.total_length_m matches actual lengths",
        errors,
    )

    check(
        source.get("sha256") == EXPECTED["source_sha256"],
        "JSON contains the expected original PDF SHA-256",
        errors,
    )

    pdf_hash = None
    if pdf_path.is_file():
        pdf_hash = sha256_file(pdf_path)
        check(
            pdf_hash == EXPECTED["source_sha256"],
            "Actual PDF SHA-256 matches the recorded source hash",
            errors,
        )

        try:
            import pdfplumber

            with pdfplumber.open(str(pdf_path)) as pdf:
                page_count = len(pdf.pages)

            check(page_count == 33, "PDF contains 33 pages", errors)

        except ImportError:
            warnings.append(
                "pdfplumber is not installed; PDF page count not checked"
            )
        except Exception as exc:
            errors.append(f"Cannot inspect PDF pages: {exc}")

    # Check review CSV against the JSON REVIEW records.
    if review_path.is_file():
        try:
            with review_path.open(
                "r", encoding="utf-8-sig", newline=""
            ) as stream:
                reader = csv.DictReader(stream, delimiter=";")
                review_rows = list(reader)
                columns = set(reader.fieldnames or [])

            check(
                REVIEW_CSV_COLUMNS <= columns,
                "Review CSV has the expected header",
                errors,
            )

            csv_orders = {
                int(row["order"])
                for row in review_rows
                if row.get("order", "").strip()
            }

            check(
                csv_orders == EXPECTED_REVIEW_ORDERS,
                "Review CSV contains no records",
                errors,
            )

            json_review = {
                section["order"]: section
                for section in sections
                if section.get("verification_status") == "REVIEW"
            }

            csv_by_order = {
                int(row["order"]): row
                for row in review_rows
                if row.get("order", "").strip()
            }

            for order, section in json_review.items():
                row = csv_by_order.get(order)
                if row is None:
                    errors.append(
                        f"Review CSV missing section {order}"
                    )
                    continue

                if row.get("section_id") != section.get("section_id"):
                    errors.append(
                        f"Review CSV section_id mismatch at {order}"
                    )

                if row.get("name_as_in_source") != section.get(
                    "name_as_in_source"
                ):
                    errors.append(
                        f"Review CSV source name mismatch at {order}"
                    )

                if row.get("length_m", "").strip() != str(
                    section.get("length_m")
                ):
                    errors.append(
                        f"Review CSV length mismatch at {order}"
                    )

            check(
                not any("Review CSV" in e for e in errors),
                "Review CSV values match JSON REVIEW entries",
                errors,
            )

        except Exception as exc:
            errors.append(f"Cannot validate review CSV: {exc}")

    # Export all REVIEW records for convenient manual PDF inspection.
    review_export = report_dir / "independent_review_export.csv"
    with review_export.open(
        "w", encoding="utf-8-sig", newline=""
    ) as stream:
        fields = [
            "order", "section_id", "source_page", "road_number",
            "road_category", "length_m", "name_as_in_source",
            "start_point", "end_point", "verification_notes",
        ]
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()

        for section in sections:
            if section.get("verification_status") == "REVIEW":
                row = dict(section)
                row["verification_notes"] = " | ".join(
                    section.get("verification_notes", [])
                )
                writer.writerow({
                    field: row.get(field)
                    for field in fields
                })

    # Produce a machine-readable result.
    result = {
        "checked_at_utc": datetime.now(timezone.utc).isoformat(),
        "edition_id": EXPECTED["edition_id"],
        "json_file": str(json_path),
        "pdf_file": str(pdf_path),
        "pdf_sha256_actual": pdf_hash,
        "sections_total": len(sections),
        "sections_ok": statuses["OK"],
        "sections_review": statuses["REVIEW"],
        "total_length_m": sum(lengths),
        "category_counts": dict(categories),
        "review_orders": sorted(review_orders),
        "errors": errors,
        "warnings": warnings,
        "passed": len(errors) == 0,
    }

    result_path = report_dir / "independent_validation.json"
    result_path.write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    report_path = report_dir / "independent_validation_report.md"
    lines = [
        "# Independent validation report",
        "",
        f"- Edition: `{EXPECTED['edition_id']}`",
        f"- Sections: **{len(sections)}**",
        f"- OK: **{statuses['OK']}**",
        f"- REVIEW: **{statuses['REVIEW']}**",
        f"- Total length: **{sum(lengths)} m**",
        f"- PDF SHA-256: `{pdf_hash}`",
        f"- Result: **{'PASS' if not errors else 'FAIL'}**",
        "",
        "## Category counts",
        "",
    ]

    for category in sorted(categories):
        lines.append(f"- {category}: {categories[category]}")

    lines.extend(["", "## Errors", ""])
    lines.extend([f"- {item}" for item in errors] or ["- None"])

    lines.extend(["", "## Warnings", ""])
    lines.extend([f"- {item}" for item in warnings] or ["- None"])

    lines.extend([
        "",
        "## Scope of this check",
        "",
        "The script checks structural consistency only. "
        "It does not certify that source names and lengths visually "
        "match the PDF. The ten formerly disputed entries were checked "
        "visually against the PDF: see `manual_pdf_check.md`.",
        "",
        "Entries still in REVIEW are listed in `independent_review_export.csv`.",
        "",
    ])

    report_path.write_text(
        "\n".join(lines),
        encoding="utf-8",
    )

    print()
    print("=" * 68)
    print(f"RESULT: {'PASS' if not errors else 'FAIL'}")
    print(f"Report: {report_path}")
    print(f"JSON:   {result_path}")
    print(f"Review: {review_export}")
    print("=" * 68)

    return 0 if not errors else 1


if __name__ == "__main__":
    sys.exit(main())
