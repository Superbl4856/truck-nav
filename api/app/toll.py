"""Расчёт стоимости проезда по платным дорогам Польши (e-TOLL) для тяжёлых ТС."""
from __future__ import annotations

import json
import re
from datetime import date
from pathlib import Path

import yaml

from .gpx import encode_polyline6

ROAD_CLASS_AS = {"motorway", "trunk"}
PRIVATE = "PRIVATE"  # метка в справочнике: платная дорога частного оператора, не e-TOLL
PLANNED_EXPANSION_DATE = date(2027, 3, 16)  # только проект: платным не красим
CATEGORY_LABELS = {
    "AS": "автострады и скоростные дороги (A, S)",
    "GPG": "главные дороги (GP, G)",
}


def load_tariffs(path: str) -> dict:
    with open(path, encoding="utf-8") as f:
        data = yaml.safe_load(f)
    data["periods"].sort(key=lambda p: str(p["valid_from"]))
    return data


def pick_period(tariffs: dict, on_date: date) -> tuple[dict, str | None]:
    chosen = None
    for p in tariffs["periods"]:
        if str(p["valid_from"]) <= on_date.isoformat():
            chosen = p
    if chosen is None:
        first = tariffs["periods"][0]
        return first, (f"Тарифа на {on_date} нет в базе, использован ближайший "
                       f"(с {first['valid_from']}).")
    return chosen, None


def vehicle_keys(gvw_t: float, euro_class: int, zero_emission: bool = False):
    """(класс по массе или None, группа EURO). e-TOLL берут при ДМС > 3,5 т."""
    if gvw_t <= 3.5:
        weight_key = None
    elif gvw_t < 12:
        weight_key = "lt12"
    else:
        weight_key = "ge12"
    if zero_emission or euro_class >= 5:
        euro_key = "euro5_6"
    elif euro_class == 4:
        euro_key = "euro4"
    elif euro_class == 3:
        euro_key = "euro3"
    else:
        euro_key = "euro0_2"
    return weight_key, euro_key


def load_private_ways(extra_path: str | None):
    """Платные дороги частных операторов (оранжевые): ({way_id: 'PRIVATE'}, [предупреждения]).
    Платность по e-TOLL отсюда не берётся: она определяется только по сети etoll_net."""
    if not (extra_path and Path(extra_path).is_file()):
        return {}, ["Нет файла data/toll_network.json: платные дороги частных операторов (оранжевые) не показываются. "
                    "Запустите update.bat."]
    ex = json.loads(Path(extra_path).read_text(encoding="utf-8"))
    return {int(k): PRIVATE for k in (ex.get("private") or {})}, []


def _category_from_edge(edge: dict) -> str:
    return "AS" if edge.get("road_class") in ROAD_CLASS_AS else "GPG"


def compute_toll(edges: list[dict], toll_ways: dict[int, str], tariffs: dict,
                 gvw_permitted_t: float, euro_class: int,
                 zero_emission: bool = False, on_date: date | None = None, net=None) -> dict:
    on_date = on_date or date.today()
    period, period_warning = pick_period(tariffs, on_date)
    weight_key, euro_key = vehicle_keys(gvw_permitted_t, euro_class, zero_emission)
    warnings: list[str] = [period_warning] if period_warning else []
    if on_date >= PLANNED_EXPANSION_DATE:
        warnings.append(
            "С 16 марта 2027 планируется расширение платной сети примерно на 880 км (проект постановления RD341, "
            "ещё не принят, список участков не опубликован). Эти дороги здесь не учтены, стоимость может быть неполной.")

    result = {
        "currency": tariffs.get("currency", "PLN"),
        "tariff_valid_from": str(period["valid_from"]),
        "vehicle_class": {"weight": weight_key, "euro": euro_key},
        "total": 0.0,
        "toll_distance_km": 0.0,
        "sections": [],
        "private_sections": [],
        "private_km": 0.0,
        "warnings": warnings,
    }
    if weight_key is None:
        warnings.append("ДМС ≤ 3,5 т: e-TOLL не взимается.")
        return result

    rates = period["rates"][weight_key][euro_key]
    sections: list[dict] = []
    total = 0.0
    unverified_km = 0.0

    free_fast: list = []  # диагностика: автомагистрали и экспресс-дороги, не найденные в списке платных
    priv: list[dict] = []
    prev_priv = False
    gap = True  # между участками был неплатный отрезок (или это начало маршрута)
    for e in edges:
        km = float(e.get("length", 0))
        way_id = e.get("way_id")
        line = net.match(e.get("coords") or []) if net else None
        if toll_ways.get(way_id) == PRIVATE and not line:
            gap = True
            coords = [tuple(c) for c in (e.get("coords") or [])]
            names = list(e.get("names") or [])
            if prev_priv and priv:
                priv[-1]["km"] += km
                if priv[-1]["_coords"] and coords[:1] == priv[-1]["_coords"][-1:]:
                    coords = coords[1:]
                priv[-1]["_coords"] += coords
            else:
                priv.append({"roads": names, "km": km, "_coords": coords})
            prev_priv = True
            continue
        prev_priv = False
        title = None
        if net:  # e-TOLL только по сети из siatka_drog; метка toll из карты OSM не учитывается
            if not line:
                gap = True
                continue
            cat, verified, title = line["c"], True, line.get("name")
        elif way_id in toll_ways:
            cat, verified = toll_ways[way_id], True
        elif e.get("toll"):
            cat, verified = _category_from_edge(e), False
            unverified_km += km
        else:
            gap = True
            if any(re.fullmatch(r"[AS]\d+", str(n).replace(" ", "")) for n in (e.get("names") or [])):
                free_fast.append((e.get("names"), way_id, km))
            continue
        names = tuple(e.get("names") or [])
        cost = km * rates[cat]
        total += cost
        coords = [tuple(c) for c in (e.get("coords") or [])]
        last = sections[-1] if sections else None
        if last and not gap and last["_key"] == (cat, verified, names, title):
            last["km"] += km
            last["cost"] += cost
            if last["_coords"] and coords[:1] == last["_coords"][-1:]:
                coords = coords[1:]
            last["_coords"] += coords
        else:
            sections.append({"_key": (cat, verified, names, title), "category": cat, "title": title,
                             "roads": list(names), "verified": verified,
                             "rate": rates[cat], "km": km, "cost": cost,
                             "_coords": coords})
        gap = False

    for s in sections:
        s.pop("_key")
        pts = s.pop("_coords")
        s["shape"] = encode_polyline6(pts) if len(pts) >= 2 else None
        s["km"] = round(s["km"], 3)
        s["cost"] = round(s["cost"], 2)
        s["category_label"] = CATEGORY_LABELS[s["category"]]
    for q in priv:
        pts = q.pop("_coords")
        q["shape"] = encode_polyline6(pts) if len(pts) >= 2 else None
        q["km"] = round(q["km"], 3)
    result["private_sections"] = priv
    result["private_km"] = round(sum(q["km"] for q in priv), 2)
    if priv:
        warnings.append(
            f"{result['private_km']:.1f} км маршрута идут по платной дороге частного оператора "
            "(оранжевая линия): оплата на шлагбаумах оператора, не через e-TOLL и не входит в сумму e-TOLL.")
    result["sections"] = sections
    result["total"] = round(total, 2)
    result["toll_distance_km"] = round(sum(s["km"] for s in sections), 2)

    if free_fast:
        by: dict[str, list] = {}
        for ns, w, k in free_fast:
            ref = next(str(n).replace(" ", "") for n in ns if re.fullmatch(r"[AS]\d+", str(n).replace(" ", "")))
            by.setdefault(ref, []).append((w, k))
        for ref, lst in sorted(by.items()):
            ids = ", ".join(str(w) for w in sorted({w for w, _ in lst})[:12])
            warnings.append(f"Диагностика {ref}: {sum(k for _, k in lst):.1f} км не найдены в списке платных "
                            f"(справочник {len(toll_ways)} отрезков). Отрезки карты: {ids}.")
    if unverified_km > 0:
        warnings.append(
            f"{unverified_km:.1f} км помечены платными по карте, но отсутствуют в списке "
            "e-TOLL — стоимость по ним оценочная.")
    warnings.append("Расчёт ориентировочный: для оплаты ориентируйтесь на e-TOLL.")
    return result
